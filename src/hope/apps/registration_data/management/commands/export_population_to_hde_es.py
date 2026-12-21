"""One-off export of the merged population of business areas' active programs into HDE's biographic Elasticsearch."""

from argparse import ArgumentParser, BooleanOptionalAction
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import batched
import os
from typing import Any

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count, Q, QuerySet
from elasticsearch import Elasticsearch, NotFoundError
from elasticsearch.helpers import bulk

from hope.models import BusinessArea, Individual, Program

# HDE reserves this set id for documents HOPE writes itself; its set ids are UUIDs, so they never collide.
MIGRATED_DATASET_ID = "0"
APPROVED_STATUS = "approved"
DEFAULT_CHUNK_SIZE = 2000
REQUEST_TIMEOUT = 60

# Mirrors HDE `schemas.PAYLOAD_FIELDS`: the only fields HDE scores on.
TEXT_FIELDS = ("given_name", "family_name", "full_name", "middle_name", "sex", "relationship")
PHONE_FIELDS = ("phone_no", "phone_no_alternative")
# Mirrors HDE `index.hope_meta()`. HDE searches only an index carrying it, so it proves the index was created from
# HDE's template; HDE bumps `contract` when the template changes, and an older index has to be exported again.
HOPE_META = {"owner": "hope", "contract": 1}


def hde_template_name(prefix: str) -> str:
    return f"{prefix}hope_biographic"


def hde_index_name(prefix: str, program: Program) -> str:
    # The name matches HDE's template pattern `{prefix}hope_biographic_*`, so Elasticsearch builds the index from it.
    return f"{hde_template_name(prefix)}_{program.business_area.slug.lower()}.{program.code.lower()}"


def to_hde_document(individual: Individual, program: Program) -> dict[str, Any]:
    document: dict[str, Any] = {
        # HOPE resolves biographic findings by `country_workspace_id` only; the plan refuses individuals without one.
        "reference_pk": individual.country_workspace_id,
        "dataset_id": MIGRATED_DATASET_ID,
        "business_area": program.business_area.slug.lower(),
        "program_code": program.code.lower(),
        "status": APPROVED_STATUS,
        "birth_date": individual.birth_date.isoformat(),
    }
    for field in TEXT_FIELDS:
        document[field] = getattr(individual, field)
    for field in PHONE_FIELDS:
        # The same `__str__` HOPE's own index uses; phones score as exact keyword matches.
        document[field] = str(getattr(individual, field))
    return document


@dataclass(frozen=True)
class ProgramExport:
    program: Program
    population: QuerySet[Individual]
    index: str
    total: int
    index_exists: bool


class Command(BaseCommand):
    help = (
        "Export the merged population of the given business areas' active programs to HDE's biographic Elasticsearch "
        "as approved documents, into indexes created from HDE's template. Dry run unless --no-dry-run is given. "
        "Reads the HDE Elasticsearch URL from $HDE_ELASTICSEARCH_HOST."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument(
            "--business-area", dest="business_areas", nargs="+", required=True, help="Business area slugs."
        )
        parser.add_argument("--program", help="Export only the active program with this code.")
        parser.add_argument(
            "--index-prefix",
            default=os.environ.get("HDE_ELASTICSEARCH_PREFIX", ""),
            help="HDE's ELASTICSEARCH_PREFIX. Defaults to $HDE_ELASTICSEARCH_PREFIX.",
        )
        parser.add_argument("--chunk-size", type=int, default=DEFAULT_CHUNK_SIZE, help="Documents per bulk request.")
        parser.add_argument(
            "--dry-run",
            action=BooleanOptionalAction,
            default=True,
            help="Check the template and the indexes and count the individuals, create and write nothing. "
            "On by default; --no-dry-run exports.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        es_host = self._es_host()
        slugs = options["business_areas"]
        programs = self._programs(self._business_areas(slugs), slugs, options["program"])

        populations = [(program, self._population(program)) for program in programs]
        populations = [(program, queryset) for program, queryset in populations if queryset.exists()]
        if not populations:
            self.stdout.write(f"Nothing to export: no active program in {', '.join(slugs)} has a population.")
            return

        client = Elasticsearch(hosts=[es_host], request_timeout=REQUEST_TIMEOUT)
        exports, problems = self._plan(client, options["index_prefix"], populations)
        if problems:
            raise CommandError(f"Nothing was created or written: {'; '.join(problems)}")
        if options["dry_run"]:
            self.stdout.write("Dry run, nothing was created or written. Pass --no-dry-run to export.")
            return

        for export in exports:
            self._export(client, export, options["chunk_size"])

    def _plan(
        self, client: Elasticsearch, prefix: str, populations: list[tuple[Program, QuerySet[Individual]]]
    ) -> tuple[list[ProgramExport], list[str]]:
        # Every problem a read can find is collected before anything is created or written, so a run over several
        # business areas is all or nothing, and a dry run reports all of them at once.
        problems = self._template_problems(client, prefix)
        template_installed = not problems
        exports = []
        for program, queryset in populations:
            name = hde_index_name(prefix, program)
            total, cw_id_problems = self._cw_id_problems(name, queryset)
            index_exists, index_problems = self._index_problems(client, name, template_installed)
            problems += cw_id_problems + index_problems
            if index_problems:
                continue
            if index_exists:
                documents = client.count(index=name)["count"]
                self.stdout.write(
                    f"{program.code}: {name} exists with {documents} documents, {total} individuals to write"
                )
            else:
                self.stdout.write(f"{program.code}: {name} will be created, {total} individuals to write")
            exports.append(ProgramExport(program, queryset, name, total, index_exists))
        return exports, problems

    def _cw_id_problems(self, name: str, population: QuerySet[Individual]) -> tuple[int, list[str]]:
        counts = population.aggregate(
            total=Count("id"),
            # An empty id would give every such individual the same `_id`.
            without_cw_id=Count("id", filter=Q(country_workspace_id__isnull=True) | Q(country_workspace_id="")),
        )
        total, without_cw_id = counts["total"], counts["without_cw_id"]
        if not without_cw_id:
            return total, []
        problem = (
            f"{name}: {without_cw_id} of {total} individuals have no country_workspace_id, "
            "assign one to each before the export"
        )
        return total, [problem]

    def _index_problems(self, client: Elasticsearch, name: str, template_installed: bool) -> tuple[bool, list[str]]:
        """Return whether the index exists, and why it cannot be written."""
        if client.indices.exists(index=name):
            if (meta := self._index_meta(client, name)) != HOPE_META:
                return True, [f"{name} has _meta {meta}, not {HOPE_META}"]
            return True, []
        # A missing or wrong HDE template is already reported once; every new index would repeat it.
        if template_installed and (meta := self._simulated_meta(client, name)) != HOPE_META:
            problem = (
                f"{name} would be created with _meta {meta}, not {HOPE_META}: "
                "another index template takes precedence over HDE's"
            )
            return False, [problem]
        return False, []

    def _export(self, client: Elasticsearch, export: ProgramExport, chunk_size: int) -> None:
        if not export.index_exists:
            self._create_index(client, export.index)

        written = 0
        actions = self._actions(export.index, export.program, export.population, chunk_size)

        for chunk in batched(actions, chunk_size, strict=False):
            chunk_written, _ = bulk(client, chunk, chunk_size=chunk_size)
            written += chunk_written
            self.stdout.write(f"{export.program.code}: {written}/{export.total} individuals written to {export.index}")

        client.indices.refresh(index=export.index)

    def _es_host(self) -> str:
        es_host = os.environ.get("HDE_ELASTICSEARCH_HOST")
        if not es_host:
            raise CommandError("HDE Elasticsearch host missing: set HDE_ELASTICSEARCH_HOST.")
        return es_host

    def _business_areas(self, slugs: list[str]) -> list[BusinessArea]:
        business_areas = list(BusinessArea.objects.filter(slug__in=slugs))
        if unknown := sorted(set(slugs) - {business_area.slug for business_area in business_areas}):
            raise CommandError(f"Unknown business area slugs: {', '.join(unknown)}")
        return business_areas

    def _programs(self, business_areas: list[BusinessArea], slugs: list[str], code: str | None) -> QuerySet[Program]:
        programs = Program.objects.filter(business_area__in=business_areas, status=Program.ACTIVE)
        if code:
            programs = programs.filter(code=code)
            if not programs.exists():
                raise CommandError(f"No active program with code {code} in {', '.join(slugs)}.")
        return programs.select_related("business_area").order_by("business_area__slug", "code")

    def _template_problems(self, client: Elasticsearch, prefix: str) -> list[str]:
        # Without the template, creating an index would fall back to dynamic mapping: no analyzers, no similarity.
        name = hde_template_name(prefix)
        try:
            response = client.indices.get_index_template(name=name)
        except NotFoundError:
            return [f"HDE has not installed the index template {name}"]
        template = response["index_templates"][0]["index_template"].get("template", {})
        if (meta := template.get("mappings", {}).get("_meta")) != HOPE_META:
            return [f"index template {name} has _meta {meta}, not {HOPE_META}"]
        return []

    def _index_meta(self, client: Elasticsearch, name: str) -> dict[str, Any] | None:
        response = client.indices.get_mapping(index=name)
        return next(iter(response.values()))["mappings"].get("_meta")

    def _simulated_meta(self, client: Elasticsearch, name: str) -> dict[str, Any] | None:
        # Elasticsearch applies only the matching index template with the highest priority, so HDE's template being
        # installed does not mean it is the one an index with this name gets.
        response = client.indices.simulate_index_template(name=name)
        return response["template"].get("mappings", {}).get("_meta")

    def _create_index(self, client: Elasticsearch, name: str) -> None:
        # No body: the settings and mapping come from HDE's template. Checked again, because the templates can change
        # between the plan and this call.
        client.indices.create(index=name)
        if (meta := self._index_meta(client, name)) != HOPE_META:
            client.indices.delete(index=name)
            raise CommandError(
                f"{name} was not created from HDE's template (_meta {meta}, not {HOPE_META}), so it was deleted. "
                "Run the export again once the template is fixed: indexes already written are reused."
            )

    def _population(self, program: Program) -> QuerySet[Individual]:
        # Several individuals can share a CW id (withdrawing releases it); the last one written keeps the `_id`.
        # `_resolve_id_to_hope_pk` uses the same order to pick one individual per CW id.
        # So ES keeps the data of the same individual that HOPE links the findings to.
        return (
            Individual.available_objects.filter(program=program)
            .only("id", "country_workspace_id", "birth_date", *TEXT_FIELDS, *PHONE_FIELDS)
            .order_by("-withdrawn", "created_at", "id")
        )

    def _actions(
        self, name: str, program: Program, queryset: QuerySet[Individual], chunk_size: int
    ) -> Iterator[dict[str, Any]]:
        for individual in queryset.iterator(chunk_size=chunk_size):
            document = to_hde_document(individual, program)
            yield {
                "_index": name,
                "_id": f"{MIGRATED_DATASET_ID}:{document['reference_pk']}",
                "_source": document,
            }
