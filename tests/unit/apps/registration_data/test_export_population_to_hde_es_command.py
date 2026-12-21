from collections.abc import Generator
from datetime import UTC, date, datetime
from io import StringIO
from typing import Any
from unittest import mock
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from elasticsearch import NotFoundError
import pytest

from extras.test_utils.factories import BusinessAreaFactory, IndividualFactory, ProgramFactory
from hope.models import BusinessArea, Individual, MergeStatusModel, Program

pytestmark = pytest.mark.django_db

COMMAND_MODULE = "hope.apps.registration_data.management.commands.export_population_to_hde_es"
ES_HOST = "https://hde-es.test:9200"
HOPE_META = {"owner": "hope", "contract": 1}


@pytest.fixture
def es_client_class(monkeypatch: pytest.MonkeyPatch) -> Generator[mock.MagicMock]:
    # HDE has installed its template, no population index exists yet, and a new one would be built from the template.
    monkeypatch.setenv("HDE_ELASTICSEARCH_HOST", ES_HOST)
    with patch(f"{COMMAND_MODULE}.Elasticsearch") as client_class:
        indices = client_class.return_value.indices
        indices.get_index_template.return_value = {
            "index_templates": [
                {"name": "hope_biographic", "index_template": {"template": {"mappings": {"_meta": HOPE_META}}}}
            ]
        }
        indices.exists.return_value = False
        indices.simulate_index_template.return_value = {"template": {"mappings": {"_meta": HOPE_META}}}
        indices.get_mapping.side_effect = lambda index: {index: {"mappings": {"_meta": HOPE_META}}}
        client_class.return_value.count.return_value = {"count": 5}
        yield client_class


@pytest.fixture
def es_client(es_client_class: mock.MagicMock) -> mock.MagicMock:
    return es_client_class.return_value


@pytest.fixture
def written_actions() -> Generator[list[dict]]:
    actions: list[dict] = []

    def consume(client: Any, generator: Any, **kwargs: Any) -> tuple[int, list]:
        batch = list(generator)
        actions.extend(batch)
        return len(batch), []

    with patch(f"{COMMAND_MODULE}.bulk", side_effect=consume):
        yield actions


@pytest.fixture
def afghanistan() -> BusinessArea:
    return BusinessAreaFactory(slug="afghanistan", name="Afghanistan")


@pytest.fixture
def ukraine_individual() -> Individual:
    ukraine = BusinessAreaFactory(slug="ukraine", name="Ukraine")
    ukraine_program = ProgramFactory(business_area=ukraine, code="gh78")
    return IndividualFactory(business_area=ukraine, program=ukraine_program, country_workspace_id="cw-ua-1")


@pytest.fixture
def program(afghanistan: BusinessArea) -> Program:
    return ProgramFactory(business_area=afghanistan, code="ab12")


@pytest.fixture
def other_program(afghanistan: BusinessArea) -> Program:
    return ProgramFactory(business_area=afghanistan, code="cd34")


@pytest.fixture
def individual(program: Program) -> Individual:
    return IndividualFactory(
        business_area=program.business_area,
        program=program,
        country_workspace_id="cw-17",
        given_name="Amina",
        family_name="Yusuf",
        full_name="Amina Yusuf",
        middle_name="",
        birth_date=date(1990, 4, 12),
        phone_no="+48500100200",
        phone_no_alternative="",
        sex="FEMALE",
        relationship="HEAD",
    )


@pytest.fixture
def three_individuals(program: Program) -> list[Individual]:
    return [
        IndividualFactory(business_area=program.business_area, program=program, country_workspace_id=f"cw-{number}")
        for number in range(3)
    ]


@pytest.fixture
def finished_program_individual(afghanistan: BusinessArea) -> Individual:
    finished_program = ProgramFactory(business_area=afghanistan, code="ef56", status=Program.FINISHED)
    return IndividualFactory(business_area=afghanistan, program=finished_program, country_workspace_id="cw-ef-1")


@pytest.fixture
def individual_without_cw_id(program: Program, missing_cw_id: str | None) -> Individual:
    return IndividualFactory(business_area=program.business_area, program=program, country_workspace_id=missing_cw_id)


@pytest.fixture
def withdrawn_individual_without_cw_id(program: Program) -> Individual:
    return IndividualFactory(
        business_area=program.business_area, program=program, country_workspace_id=None, withdrawn=True
    )


@pytest.fixture
def not_exported_individuals(program: Program) -> list[Individual]:
    return [
        IndividualFactory(
            business_area=program.business_area, program=program, rdi_merge_status=MergeStatusModel.PENDING
        ),
        IndividualFactory(business_area=program.business_area, program=program, is_removed=True),
    ]


@pytest.fixture
def withdrawn_individual(program: Program) -> Individual:
    return IndividualFactory(
        business_area=program.business_area, program=program, country_workspace_id="cw-withdrawn", withdrawn=True
    )


@pytest.fixture
def live_and_withdrawn_sharing_cw_id(program: Program) -> None:
    # The live individual is the oldest, so only `withdrawn` can put it last.
    live = IndividualFactory(
        business_area=program.business_area, program=program, country_workspace_id="cw-17", given_name="Live"
    )
    withdrawn = IndividualFactory(
        business_area=program.business_area,
        program=program,
        country_workspace_id="cw-17",
        given_name="Withdrawn",
        withdrawn=True,
    )
    Individual.all_objects.filter(pk=live.pk).update(created_at=datetime(2024, 1, 1, tzinfo=UTC))
    Individual.all_objects.filter(pk=withdrawn.pk).update(created_at=datetime(2025, 1, 1, tzinfo=UTC))


@pytest.fixture
def withdrawn_sharing_cw_id(program: Program) -> None:
    # The newer one is created first, so insertion order cannot put it last.
    newer = IndividualFactory(
        business_area=program.business_area,
        program=program,
        country_workspace_id="cw-17",
        given_name="Newer",
        withdrawn=True,
    )
    older = IndividualFactory(
        business_area=program.business_area,
        program=program,
        country_workspace_id="cw-17",
        given_name="Older",
        withdrawn=True,
    )
    Individual.all_objects.filter(pk=newer.pk).update(created_at=datetime(2025, 6, 1, tzinfo=UTC))
    Individual.all_objects.filter(pk=older.pk).update(created_at=datetime(2025, 1, 1, tzinfo=UTC))


@pytest.fixture
def other_program_individual(other_program: Program) -> Individual:
    return IndividualFactory(
        business_area=other_program.business_area, program=other_program, country_workspace_id="cw-cd-1"
    )


def test_export_writes_individual_as_approved_hde_document(
    es_client: mock.MagicMock, written_actions: list[dict], individual: Individual
) -> None:
    call_command("export_population_to_hde_es", business_areas=["afghanistan"], index_prefix="dev_", dry_run=False)

    assert written_actions == [
        {
            "_index": "dev_hope_biographic_afghanistan.ab12",
            "_id": "0:cw-17",
            "_source": {
                "reference_pk": "cw-17",
                "dataset_id": "0",
                "business_area": "afghanistan",
                "program_code": "ab12",
                "status": "approved",
                "birth_date": "1990-04-12",
                "given_name": "Amina",
                "family_name": "Yusuf",
                "full_name": "Amina Yusuf",
                "middle_name": "",
                "sex": "FEMALE",
                "relationship": "HEAD",
                "phone_no": "+48500100200",
                "phone_no_alternative": "",
            },
        }
    ]
    es_client.indices.refresh.assert_called_once_with(index="dev_hope_biographic_afghanistan.ab12")


def test_export_reads_hde_template_under_the_same_prefix(
    es_client: mock.MagicMock, written_actions: list[dict], individual: Individual
) -> None:
    call_command("export_population_to_hde_es", business_areas=["afghanistan"], index_prefix="dev_")

    es_client.indices.get_index_template.assert_called_once_with(name="dev_hope_biographic")


def test_export_creates_missing_index_without_body_so_hde_template_builds_it(
    es_client: mock.MagicMock, written_actions: list[dict], individual: Individual
) -> None:
    call_command("export_population_to_hde_es", business_areas=["afghanistan"], dry_run=False)

    es_client.indices.create.assert_called_once_with(index="hope_biographic_afghanistan.ab12")
    assert [action["_index"] for action in written_actions] == ["hope_biographic_afghanistan.ab12"]


def test_export_writes_into_existing_index_built_from_hde_template(
    es_client: mock.MagicMock, written_actions: list[dict], individual: Individual
) -> None:
    es_client.indices.exists.return_value = True

    call_command("export_population_to_hde_es", business_areas=["afghanistan"], dry_run=False)

    es_client.indices.create.assert_not_called()
    assert [action["_index"] for action in written_actions] == ["hope_biographic_afghanistan.ab12"]


def test_export_deletes_created_index_that_hde_template_did_not_build(
    es_client: mock.MagicMock, written_actions: list[dict], individual: Individual
) -> None:
    # The simulation passed, but the templates changed before the index was created.
    es_client.indices.get_mapping.side_effect = lambda index: {index: {"mappings": {}}}

    with pytest.raises(CommandError, match=r"hope_biographic_afghanistan\.ab12 was not created from HDE's template"):
        call_command("export_population_to_hde_es", business_areas=["afghanistan"], dry_run=False)

    es_client.indices.delete.assert_called_once_with(index="hope_biographic_afghanistan.ab12")
    assert written_actions == []


def test_export_skips_pending_and_removed_individuals(
    es_client: mock.MagicMock,
    written_actions: list[dict],
    individual: Individual,
    not_exported_individuals: list[Individual],
) -> None:
    call_command("export_population_to_hde_es", business_areas=["afghanistan"], dry_run=False)

    assert [action["_source"]["reference_pk"] for action in written_actions] == ["cw-17"]


def test_export_writes_withdrawn_individual(
    es_client: mock.MagicMock, written_actions: list[dict], withdrawn_individual: Individual
) -> None:
    call_command("export_population_to_hde_es", business_areas=["afghanistan"], dry_run=False)

    assert [action["_source"]["reference_pk"] for action in written_actions] == ["cw-withdrawn"]


def test_export_writes_live_individual_last_when_withdrawn_one_shares_its_cw_id(
    es_client: mock.MagicMock, written_actions: list[dict], live_and_withdrawn_sharing_cw_id: None
) -> None:
    call_command("export_population_to_hde_es", business_areas=["afghanistan"], dry_run=False)

    assert [(action["_id"], action["_source"]["given_name"]) for action in written_actions] == [
        ("0:cw-17", "Withdrawn"),
        ("0:cw-17", "Live"),
    ]


def test_export_writes_newest_withdrawn_individual_last_when_withdrawn_ones_share_cw_id(
    es_client: mock.MagicMock, written_actions: list[dict], withdrawn_sharing_cw_id: None
) -> None:
    call_command("export_population_to_hde_es", business_areas=["afghanistan"], dry_run=False)

    assert [(action["_id"], action["_source"]["given_name"]) for action in written_actions] == [
        ("0:cw-17", "Older"),
        ("0:cw-17", "Newer"),
    ]


def test_export_of_several_business_areas_writes_each_population_to_its_index(
    es_client: mock.MagicMock,
    written_actions: list[dict],
    individual: Individual,
    ukraine_individual: Individual,
) -> None:
    call_command("export_population_to_hde_es", business_areas=["afghanistan", "ukraine"], dry_run=False)

    assert [(action["_index"], action["_source"]["reference_pk"]) for action in written_actions] == [
        ("hope_biographic_afghanistan.ab12", "cw-17"),
        ("hope_biographic_ukraine.gh78", "cw-ua-1"),
    ]


def test_export_limited_to_program_writes_only_its_population(
    es_client: mock.MagicMock,
    written_actions: list[dict],
    individual: Individual,
    other_program_individual: Individual,
) -> None:
    call_command("export_population_to_hde_es", business_areas=["afghanistan"], program="cd34", dry_run=False)

    assert [action["_index"] for action in written_actions] == ["hope_biographic_afghanistan.cd34"]


def test_export_does_not_check_index_of_program_without_population(
    es_client: mock.MagicMock, written_actions: list[dict], individual: Individual, other_program: Program
) -> None:
    call_command("export_population_to_hde_es", business_areas=["afghanistan"])

    es_client.indices.exists.assert_called_once_with(index="hope_biographic_afghanistan.ab12")


def test_export_stops_before_creating_anything_when_hde_template_is_missing(
    es_client: mock.MagicMock, written_actions: list[dict], individual: Individual
) -> None:
    es_client.indices.get_index_template.side_effect = NotFoundError(
        message="resource_not_found_exception", meta=mock.MagicMock(), body={}
    )

    with pytest.raises(CommandError) as error:
        call_command("export_population_to_hde_es", business_areas=["afghanistan"], dry_run=False)

    # Reported once, not again for every index that would be created from the missing template.
    assert str(error.value) == (
        "Nothing was created or written: HDE has not installed the index template hope_biographic"
    )
    es_client.indices.create.assert_not_called()
    assert written_actions == []


@pytest.mark.parametrize(
    "mappings",
    [
        # A template from an older HDE, whose indexes HDE no longer searches.
        {"_meta": {"owner": "hope", "contract": 0}},
        {},
    ],
)
def test_export_stops_before_creating_anything_when_hde_template_has_other_meta(
    es_client: mock.MagicMock, written_actions: list[dict], individual: Individual, mappings: dict
) -> None:
    es_client.indices.get_index_template.return_value = {
        "index_templates": [{"name": "hope_biographic", "index_template": {"template": {"mappings": mappings}}}]
    }

    with pytest.raises(CommandError, match="index template hope_biographic has _meta"):
        call_command("export_population_to_hde_es", business_areas=["afghanistan"], dry_run=False)

    es_client.indices.create.assert_not_called()
    assert written_actions == []


def test_export_stops_before_creating_anything_when_another_template_would_build_new_index(
    es_client: mock.MagicMock, written_actions: list[dict], individual: Individual
) -> None:
    es_client.indices.simulate_index_template.return_value = {"template": {"mappings": {}}}

    with pytest.raises(CommandError, match="another index template takes precedence over HDE's"):
        call_command("export_population_to_hde_es", business_areas=["afghanistan"], dry_run=False)

    es_client.indices.simulate_index_template.assert_called_once_with(name="hope_biographic_afghanistan.ab12")
    es_client.indices.create.assert_not_called()
    assert written_actions == []


def test_export_stops_before_writing_when_existing_index_has_other_meta(
    es_client: mock.MagicMock, written_actions: list[dict], individual: Individual
) -> None:
    es_client.indices.exists.return_value = True
    es_client.indices.get_mapping.side_effect = lambda index: {index: {"mappings": {}}}

    with pytest.raises(CommandError, match=r"hope_biographic_afghanistan\.ab12 has _meta None"):
        call_command("export_population_to_hde_es", business_areas=["afghanistan"], dry_run=False)

    assert written_actions == []


def test_export_of_several_business_areas_creates_and_writes_nothing_when_index_of_one_has_other_meta(
    es_client: mock.MagicMock,
    written_actions: list[dict],
    individual: Individual,
    ukraine_individual: Individual,
) -> None:
    es_client.indices.exists.side_effect = lambda index: index == "hope_biographic_ukraine.gh78"
    es_client.indices.get_mapping.side_effect = lambda index: {index: {"mappings": {}}}

    with pytest.raises(CommandError, match=r"hope_biographic_ukraine\.gh78 has _meta None"):
        call_command("export_population_to_hde_es", business_areas=["afghanistan", "ukraine"], dry_run=False)

    es_client.indices.create.assert_not_called()
    assert written_actions == []


@pytest.mark.parametrize("missing_cw_id", [None, ""])
def test_export_stops_before_creating_anything_when_individual_has_no_cw_id(
    es_client: mock.MagicMock,
    written_actions: list[dict],
    individual: Individual,
    individual_without_cw_id: Individual,
) -> None:
    with pytest.raises(CommandError) as error:
        call_command("export_population_to_hde_es", business_areas=["afghanistan"], dry_run=False)

    assert str(error.value) == (
        "Nothing was created or written: hope_biographic_afghanistan.ab12: 1 of 2 individuals have no "
        "country_workspace_id, assign one to each before the export"
    )
    es_client.indices.create.assert_not_called()
    assert written_actions == []


def test_export_stops_when_withdrawn_individual_has_no_cw_id(
    es_client: mock.MagicMock,
    written_actions: list[dict],
    individual: Individual,
    withdrawn_individual_without_cw_id: Individual,
) -> None:
    with pytest.raises(CommandError, match="1 of 2 individuals have no country_workspace_id"):
        call_command("export_population_to_hde_es", business_areas=["afghanistan"], dry_run=False)

    assert written_actions == []


@pytest.mark.parametrize("missing_cw_id", [None])
def test_export_dry_run_reports_missing_cw_ids_with_index_problems(
    es_client: mock.MagicMock, written_actions: list[dict], individual_without_cw_id: Individual
) -> None:
    es_client.indices.get_index_template.side_effect = NotFoundError(
        message="resource_not_found_exception", meta=mock.MagicMock(), body={}
    )

    with pytest.raises(CommandError) as error:
        call_command("export_population_to_hde_es", business_areas=["afghanistan"])

    assert str(error.value) == (
        "Nothing was created or written: HDE has not installed the index template hope_biographic; "
        "hope_biographic_afghanistan.ab12: 1 of 1 individuals have no country_workspace_id, "
        "assign one to each before the export"
    )


def test_export_reports_progress_after_each_chunk(
    es_client: mock.MagicMock, written_actions: list[dict], three_individuals: list[Individual]
) -> None:
    stdout = StringIO()

    call_command(
        "export_population_to_hde_es", business_areas=["afghanistan"], chunk_size=2, dry_run=False, stdout=stdout
    )

    assert stdout.getvalue() == (
        "ab12: hope_biographic_afghanistan.ab12 will be created, 3 individuals to write\n"
        "ab12: 2/3 individuals written to hope_biographic_afghanistan.ab12\n"
        "ab12: 3/3 individuals written to hope_biographic_afghanistan.ab12\n"
    )
    assert len(written_actions) == 3


def test_export_is_dry_run_by_default_and_reports_indexes_to_create_and_reuse(
    es_client: mock.MagicMock,
    written_actions: list[dict],
    individual: Individual,
    other_program_individual: Individual,
) -> None:
    es_client.indices.exists.side_effect = lambda index: index == "hope_biographic_afghanistan.cd34"
    stdout = StringIO()

    call_command("export_population_to_hde_es", business_areas=["afghanistan"], stdout=stdout)

    assert stdout.getvalue() == (
        "ab12: hope_biographic_afghanistan.ab12 will be created, 1 individuals to write\n"
        "cd34: hope_biographic_afghanistan.cd34 exists with 5 documents, 1 individuals to write\n"
        "Dry run, nothing was created or written. Pass --no-dry-run to export.\n"
    )
    es_client.indices.create.assert_not_called()
    es_client.indices.refresh.assert_not_called()
    assert written_actions == []


def test_export_dry_run_reports_every_problem_at_once(
    es_client: mock.MagicMock,
    written_actions: list[dict],
    individual: Individual,
    other_program_individual: Individual,
) -> None:
    # ab12 would be built by another template; cd34 exists, but not from HDE's template.
    es_client.indices.exists.side_effect = lambda index: index == "hope_biographic_afghanistan.cd34"
    es_client.indices.simulate_index_template.return_value = {"template": {"mappings": {}}}
    es_client.indices.get_mapping.side_effect = lambda index: {index: {"mappings": {}}}

    with pytest.raises(CommandError) as error:
        call_command("export_population_to_hde_es", business_areas=["afghanistan"])

    assert str(error.value) == (
        "Nothing was created or written: "
        f"hope_biographic_afghanistan.ab12 would be created with _meta None, not {HOPE_META}: "
        "another index template takes precedence over HDE's; "
        f"hope_biographic_afghanistan.cd34 has _meta None, not {HOPE_META}"
    )


def test_export_skips_programs_that_are_not_active(
    es_client: mock.MagicMock,
    written_actions: list[dict],
    individual: Individual,
    finished_program_individual: Individual,
) -> None:
    call_command("export_population_to_hde_es", business_areas=["afghanistan"], dry_run=False)

    es_client.indices.exists.assert_called_once_with(index="hope_biographic_afghanistan.ab12")
    assert [action["_index"] for action in written_actions] == ["hope_biographic_afghanistan.ab12"]


def test_export_without_population_reports_nothing_to_export(
    es_client_class: mock.MagicMock, written_actions: list[dict], program: Program
) -> None:
    stdout = StringIO()

    call_command("export_population_to_hde_es", business_areas=["afghanistan"], stdout=stdout)

    assert stdout.getvalue() == "Nothing to export: no active program in afghanistan has a population.\n"
    es_client_class.assert_not_called()


def test_export_reads_es_host_from_environment(
    es_client_class: mock.MagicMock, written_actions: list[dict], individual: Individual
) -> None:
    call_command("export_population_to_hde_es", business_areas=["afghanistan"])

    assert es_client_class.call_args.kwargs["hosts"] == [ES_HOST]


def test_export_without_es_host_raises(afghanistan: BusinessArea, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HDE_ELASTICSEARCH_HOST", raising=False)

    with pytest.raises(CommandError, match="HDE Elasticsearch host missing"):
        call_command("export_population_to_hde_es", business_areas=["afghanistan"])


def test_export_rejects_unknown_business_area(es_client: mock.MagicMock, afghanistan: BusinessArea) -> None:
    with pytest.raises(CommandError, match="Unknown business area slugs: nowhere"):
        call_command("export_population_to_hde_es", business_areas=["afghanistan", "nowhere"])


def test_export_rejects_unknown_program(es_client: mock.MagicMock, program: Program) -> None:
    with pytest.raises(CommandError, match="No active program with code zz99 in afghanistan"):
        call_command("export_population_to_hde_es", business_areas=["afghanistan"], program="zz99")
