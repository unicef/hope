"""Add individuals to existing households from an xlsx list, one Add Individual ticket per row.

Imitates UI path - creating Add Individual Grievance Ticket, approving it
and closing 1 individual at a time.

Columns are matched against ``core_fields_attributes`` by ``xlsx_field``, so the file may carry any
writable core individual column; anything ending in ``_i_f`` is coerced by its flexible attribute
type and stored as a flex field. A row is skipped when its household already holds at least as many
individuals with the same full name and birth date as the rows seen so far in this run, so an
interrupted run can be repeated and rows sharing one name and birth date are still each created once.

Before any row is processed, every programme name, household id and, when the file carries an
``individual_unicef_id`` column, household member is resolved in bulk. A household must be merged and
not removed in the row's programme, and the member must belong to that household. With ``apply=True``
any such problem stops the run before anything is written. A row whose relationship is ``HEAD`` is
still created, but reported as a warning: closing it makes that individual the head of household and
sets every other member's relationship to unknown. The summary counts the individuals in the listed
households before and after the run and checks the difference against the rows created.

Documents follow the XLSX import convention: ``<document type key>_no_i_c`` holds the number and
``<document type key>_issuer_i_c`` the issuing country (ISO3, ISO2 or name), eg ``national_id_no_i_c``.
A blank number means no document; a blank issuer falls back to ``default_document_issuer``. A number
already used for that type and country in the programme, or repeated in the file, fails the row.

Options for files that do not follow the default layout:
- ``program_name`` is used for every row whose file has no ``programme_name`` value;
- ``column_aliases`` renames file columns (applied together, so two columns can swap names);
- ``defaults`` gives values for individual fields that the row leaves blank, eg the relationship;
- ``member_relationships`` additionally requires the ``individual_unicef_id`` member to have one of
  these relationships to the head (eg ``HEAD`` or ``WIFE_HUSBAND``);
- ``header_row`` and ``first_data_row`` (1-based, default 1 and 2) skip title or instruction rows, eg
  ``first_data_row=3`` when row 2 describes the columns.

Zero-width spaces are removed from every cell, as they are invisible but break name matching and search.

No notifications are sent: the ticket is created and closed below the API layer that emits them.

The HOPE IDs of the new individuals are printed and returned in ``result["created_ids"]``. With
``created_ids_path`` each one is also appended to that file as soon as it is created, one per line, so an
interrupted run still leaves the IDs a rollback needs. To undo a run,
hard delete them with their documents and tickets - validate first, then apply:
    rollback_individuals("myanmar", result["created_ids"])
    rollback_individuals("myanmar", result["created_ids"], apply=True)
Roll back only before the individuals are used anywhere (payments, grievances, roles); the rollback
refuses an individual that anything else still references.

Run from Django shell, validating first:
    from hope.one_time_scripts.bulk_add_individuals import bulk_add_individuals
    bulk_add_individuals("/tmp/newborns.xlsx", "myanmar", "service.account@unicef.org")
    bulk_add_individuals("/tmp/newborns.xlsx", "myanmar", "service.account@unicef.org", apply=True)

Egypt newborns (columns hh_unicef_id, unicef_id = head or spouse, national_id_no_i_c,
national_id_issuer_i_c, full_name_i_c, gender_i_c, birth_date_i_c):
    bulk_add_individuals(
        "/tmp/egypt_newborns.xlsx",
        "egypt",
        "service.account@unicef.org",
        program_name="<programme name>",
        column_aliases={"hh_unicef_id": "unicef_id", "unicef_id": "individual_unicef_id"},
        defaults={"relationship": "SON_DAUGHTER"},
        member_relationships=("HEAD", "WIFE_HUSBAND"),
        default_document_issuer="EGY",
    )
"""

from collections import Counter
import datetime
from typing import Any, Iterator

from django.db import DEFAULT_DB_ALIAS, transaction
from django.db.models import F
from django.db.models.deletion import Collector
from django.utils import timezone
import openpyxl
from openpyxl.worksheet.worksheet import Worksheet

from hope.apps.core.field_attributes.core_fields_attributes import FieldFactory
from hope.apps.core.field_attributes.fields_types import (
    TYPE_BOOL,
    TYPE_DATE,
    TYPE_DECIMAL,
    TYPE_IMAGE,
    TYPE_INTEGER,
    TYPE_SELECT_MANY,
    TYPE_SELECT_ONE,
    Scope,
)
from hope.apps.core.utils import serialize_flex_attributes
from hope.apps.grievance.models import GrievanceTicket
from hope.apps.grievance.services.data_change.add_individual_service import AddIndividualService
from hope.apps.grievance.services.data_change.utils import verify_flex_fields
from hope.apps.grievance.services.ticket_status_changer_service import TicketStatusChangerService
from hope.apps.grievance.utils import clear_cache
from hope.apps.household.const import HEAD
from hope.apps.household.services.household_recalculate_data import recalculate_data
from hope.models import (
    BusinessArea,
    Country,
    Document,
    DocumentType,
    Household,
    Individual,
    Program,
    User,
    log_create,
)
from hope.models.utils import MergeStatusModel

PROGRAM_NAME_COLUMN = "programme_name"
HOUSEHOLD_ID_COLUMN = "unicef_id"
# An existing member of the household named on the row, used only to cross-check the household id.
MEMBER_ID_COLUMN = "individual_unicef_id"
FLEX_FIELD_SUFFIX = "_i_f"
DOCUMENT_NUMBER_SUFFIX = "_no_i_c"
DOCUMENT_ISSUER_SUFFIX = "_issuer_i_c"
# Set by the closing service itself, so a cell value would clash with it.
SERVICE_OWNED_FIELDS = frozenset({"first_registration_date"})
REQUIRED_FIELDS = ("full_name", "sex", "birth_date", "relationship")
DUPLICATE_KEY_FIELDS = ("full_name", "birth_date")
DEFAULTS: dict[str, Any] = {"estimated_birth_date": False}
TEXT_DATE_FORMAT = "%d/%m/%Y"
TRUE_VALUES = frozenset({"true", "yes", "1", "y"})
FALSE_VALUES = frozenset({"false", "no", "0", "n"})
DEFAULT_DESCRIPTION = "Bulk add individuals"
HEAD_WARNING = "relationship HEAD makes this individual the head of household and sets every other member to UNKNOWN"
# Columns spelled differently in the country office file from the platform name they write.
COLUMN_ALIASES = {"relationship to hh": "relationship_i_c"}
# What a hard delete of an individual added by this script may remove along with it.
ROLLBACK_CASCADE_ALLOWED = frozenset({"Individual", "Document", "IndividualIdentity"})
ZERO_WIDTH_SPACE = "\u200b"


def _clean_text(value: Any) -> str:
    return str(value).replace(ZERO_WIDTH_SPACE, "").strip()


def _parse_date(value: Any) -> datetime.date:
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    text = _clean_text(value)
    if not text:
        raise ValueError(f"unreadable date {value!r}")
    return datetime.datetime.strptime(text, TEXT_DATE_FORMAT).date()


def _parse_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    text = _clean_text(value).lower()
    if text in TRUE_VALUES:
        return True
    if text in FALSE_VALUES:
        return False
    raise ValueError(f"unreadable boolean {value!r}")


def _coerce(value: Any, field_type: str) -> Any:
    if field_type == TYPE_DATE:
        return _parse_date(value)
    if field_type == TYPE_BOOL:
        return _parse_bool(value)
    if field_type == TYPE_INTEGER:
        return int(value)
    if field_type == TYPE_DECIMAL:
        return float(value)
    if field_type == TYPE_SELECT_MANY:
        if isinstance(value, list):
            return value
        return [part.strip() for part in _clean_text(value).split(",") if part.strip()]
    return _clean_text(value)


def _individual_core_attributes() -> dict[str, dict]:
    """Map xlsx column name to the core field attribute it writes, for writable Individual fields.

    Computed attributes such as ``age`` and the document attributes share the scope but are not
    Individual columns; passing one to ``Individual.objects.create`` raises TypeError. Image attributes
    cannot be read from a cell, and ``SERVICE_OWNED_FIELDS`` are filled by the closing service.
    """
    # actually existing columns on Individual model
    concrete = {f.name for f in Individual._meta.get_fields() if getattr(f, "concrete", False)}
    factory = FieldFactory.from_scope(Scope.GLOBAL).associated_with_individual()
    return {
        a["xlsx_field"]: a
        for a in factory
        if a["name"] in concrete and a["name"] not in SERVICE_OWNED_FIELDS and a["type"] != TYPE_IMAGE
    }


def _coerce_core_value(attribute: dict, value: Any) -> Any:
    coerced = _coerce(value, attribute["type"])
    choices = {choice["value"] for choice in attribute.get("choices") or []}
    if attribute["type"] == TYPE_SELECT_ONE and choices and coerced not in choices:
        raise ValueError(f"invalid {coerced!r} for {attribute['xlsx_field']}, expected one of {sorted(choices)}")
    return coerced


def _coerce_flex_value(attribute: dict | None, value: Any) -> Any:
    if attribute is None:
        # unknown name: leave the text for verify_flex_fields to reject
        return _clean_text(value)
    if attribute["type"] == TYPE_DATE:
        return _parse_date(value).isoformat()
    if attribute["type"] == TYPE_DECIMAL:
        # verify_flex_fields expects decimals as text
        return _clean_text(value)
    return _coerce(value, attribute["type"])


def _validate_model_choices(data: dict) -> None:
    """Enforce that selected values correspond to model fields choices"""
    for name, value in data.items():
        if name in ("flex_fields", "documents") or value in (None, ""):
            continue
        allowed = {choice for choice, _label in getattr(Individual._meta.get_field(name), "choices", None) or []}
        if not allowed:
            continue
        values = value if isinstance(value, list) else [value]
        invalid = [item for item in values if item not in allowed]
        if invalid:
            raise ValueError(f"invalid {invalid[0]!r} for {name}, expected one of {sorted(allowed)}")


def _load_countries() -> dict[str, str]:
    """ISO3 code of every country, keyed by its lower-cased ISO3, ISO2, name and short name."""
    countries: dict[str, str] = {}
    for iso_code3, iso_code2, name, short_name in Country.objects.values_list(
        "iso_code3", "iso_code2", "name", "short_name"
    ):
        for alias in (iso_code3, iso_code2, name, short_name):
            countries[alias.lower()] = iso_code3
    return countries


def _document_type_keys(header: list, core_attributes: dict[str, dict]) -> list[str]:
    """Document type keys whose number column is in the file; core columns such as phone_no_i_c are not."""
    return [
        column.removesuffix(DOCUMENT_NUMBER_SUFFIX)
        for column in header
        if column and column.endswith(DOCUMENT_NUMBER_SUFFIX) and column not in core_attributes
    ]


def _build_documents(
    row: dict, document_keys: list[str], countries: dict[str, str], default_issuer: str | None
) -> list[dict]:
    documents = []
    for key in document_keys:
        number = row.get(f"{key}{DOCUMENT_NUMBER_SUFFIX}")
        if number in (None, "") or not _clean_text(number):
            continue
        issuer = row.get(f"{key}{DOCUMENT_ISSUER_SUFFIX}")
        issuer_text = _clean_text(issuer) if issuer not in (None, "") else (default_issuer or "")
        if not issuer_text:
            raise ValueError(f"missing {key}{DOCUMENT_ISSUER_SUFFIX} for document {_clean_text(number)}")
        country = countries.get(issuer_text.lower())
        if country is None:
            raise ValueError(f"unknown country {issuer_text!r} for {key}{DOCUMENT_ISSUER_SUFFIX}")
        if isinstance(number, float) and number.is_integer():
            number = int(number)
        documents.append({"key": key, "country": country, "number": _clean_text(number)})
    return documents


def _check_documents(
    documents: list[dict], program: Program, document_types: set[str], seen_documents: set[tuple]
) -> None:
    """Fail the row on what would make closing the ticket raise, before anything is written."""
    for document in documents:
        if document["key"] not in document_types:
            raise ValueError(f"document type {document['key']!r} does not exist")
        fingerprint = (program.pk, document["key"], document["country"], document["number"])
        if fingerprint in seen_documents:
            raise ValueError(f"{document['key']} {document['number']} repeated in the file")
        if Document.objects.filter(
            document_number=document["number"],
            type__key=document["key"],
            country__iso_code3=document["country"],
            program=program,
            status=Document.STATUS_VALID,
        ).exists():
            raise ValueError(f"{document['key']} {document['number']} already exists in programme {program.name}")
    for document in documents:
        seen_documents.add((program.pk, document["key"], document["country"], document["number"]))


def _build_individual_data(
    row: dict,
    core_attributes: dict[str, dict],
    flex_attributes: dict[str, dict],
    defaults: dict[str, Any] | None = None,
) -> dict:
    data = {**DEFAULTS, **(defaults or {})}
    for column, value in row.items():
        attribute = core_attributes.get(column)
        if attribute is None or value in (None, ""):
            continue
        data[attribute["name"]] = _coerce_core_value(attribute, value)
    data["flex_fields"] = {
        column: _coerce_flex_value(flex_attributes.get(column), value)
        for column, value in row.items()
        if column and column.endswith(FLEX_FIELD_SUFFIX) and value not in (None, "")
    }
    missing = [name for name in REQUIRED_FIELDS if not data.get(name)]
    if missing:
        raise ValueError(f"missing required {', '.join(missing)}")
    absent = [name for name in DUPLICATE_KEY_FIELDS if name not in data]
    if absent:
        raise ValueError(f"duplicate key field(s) not in the row: {', '.join(absent)}")
    _validate_model_choices(data)
    verify_flex_fields(dict(data["flex_fields"]), "individuals")
    return data


def _load_programs(rows: list[tuple[int, dict]], business_area: BusinessArea) -> dict[str, Program]:
    names = {_clean_text(row.get(PROGRAM_NAME_COLUMN) or "") for _row_number, row in rows}
    return {program.name: program for program in Program.objects.filter(business_area=business_area, name__in=names)}


def _load_households(
    rows: list[tuple[int, dict]], programs: dict[str, Program]
) -> tuple[dict[tuple[str, Any], Household], dict[tuple[str, Any], str]]:
    """Usable households keyed by (unicef_id, program pk), and why the other matching ones are not."""
    unicef_ids = {_clean_text(row.get(HOUSEHOLD_ID_COLUMN) or "") for _row_number, row in rows}
    program_ids = [program.pk for program in programs.values()]
    households = {
        (household.unicef_id, household.program_id): household
        for household in Household.objects.filter(program_id__in=program_ids, unicef_id__in=unicef_ids)
    }
    unusable = {
        (unicef_id, program_id): "removed" if is_removed else "not merged"
        for unicef_id, program_id, is_removed in Household.all_objects.filter(
            program_id__in=program_ids, unicef_id__in=unicef_ids
        )
        .exclude(is_removed=False, rdi_merge_status=MergeStatusModel.MERGED)
        .values_list("unicef_id", "program_id", "is_removed")
    }
    return households, unusable


def _load_members(
    rows: list[tuple[int, dict]], programs: dict[str, Program]
) -> dict[tuple[str, Any], tuple[str | None, str]]:
    """Household unicef_id and relationship of every referenced member, keyed by (member unicef_id, program pk)."""
    member_ids = {_clean_text(row.get(MEMBER_ID_COLUMN) or "") for _row_number, row in rows} - {""}
    if not member_ids:
        return {}
    program_ids = [program.pk for program in programs.values()]
    return {
        (unicef_id, program_id): (household_unicef_id, relationship)
        for unicef_id, program_id, household_unicef_id, relationship in Individual.objects.filter(
            program_id__in=program_ids, unicef_id__in=member_ids
        ).values_list("unicef_id", "program_id", "household__unicef_id", "relationship")
    }


def _count_individuals(households: dict[tuple[str, Any], Household]) -> int:
    return Individual.objects.filter(household_id__in=[household.pk for household in households.values()]).count()


def _resolve_program(row: dict, programs: dict[str, Program]) -> Program:
    name = _clean_text(row.get(PROGRAM_NAME_COLUMN) or "")
    if not name:
        raise ValueError(f"missing {PROGRAM_NAME_COLUMN}")
    if name not in programs:
        raise ValueError(f"programme {name!r} not found")
    return programs[name]


def _resolve_household(
    row: dict,
    program: Program,
    households: dict[tuple[str, Any], Household],
    unusable: dict[tuple[str, Any], str],
) -> Household:
    unicef_id = _clean_text(row.get(HOUSEHOLD_ID_COLUMN) or "")
    if not unicef_id:
        raise ValueError(f"missing {HOUSEHOLD_ID_COLUMN}")
    household = households.get((unicef_id, program.pk))
    if household is None:
        state = unusable.get((unicef_id, program.pk), "not found")
        raise ValueError(f"household {unicef_id} {state} in programme {program.name}")
    return household


def _check_member(
    row: dict,
    program: Program,
    household: Household,
    members: dict[tuple[str, Any], tuple[str | None, str]],
    member_relationships: tuple[str, ...] | None = None,
) -> None:
    member_id = _clean_text(row.get(MEMBER_ID_COLUMN) or "")
    if not member_id:
        return
    if (member_id, program.pk) not in members:
        raise ValueError(f"individual {member_id} not found in programme {program.name}")
    member_household, member_relationship = members[(member_id, program.pk)]
    if member_household != household.unicef_id:
        raise ValueError(f"individual {member_id} belongs to {member_household}, not {household.unicef_id}")
    if member_relationships and member_relationship not in member_relationships:
        raise ValueError(
            f"individual {member_id} is {member_relationship} in {household.unicef_id}, "
            f"expected one of {sorted(member_relationships)}"
        )


def _reference_problems(
    rows: list[tuple[int, dict]],
    programs: dict[str, Program],
    households: dict[tuple[str, Any], Household],
    unusable: dict[tuple[str, Any], str],
    members: dict[tuple[str, Any], tuple[str | None, str]],
    member_relationships: tuple[str, ...] | None = None,
) -> list[tuple[int, str]]:
    problems = []
    for row_number, row in rows:
        try:
            program = _resolve_program(row, programs)
            household = _resolve_household(row, program, households, unusable)
            _check_member(row, program, household, members, member_relationships)
        except ValueError as error:
            problems.append((row_number, str(error)))
    return problems


def _already_present(household: Household, individual_data: dict, seen: Counter) -> bool:
    """True when the household holds more individuals matching DUPLICATE_KEY_FIELDS than this run
    has already accounted for.

    Counting rather than testing existence lets several rows share one name and birth date (eg twins)
    while a repeated run still skips what an earlier run wrote.
    """
    fingerprint = (household.pk, *(individual_data[name] for name in DUPLICATE_KEY_FIELDS))
    lookup = {name: individual_data[name] for name in DUPLICATE_KEY_FIELDS}
    existing = Individual.objects.filter(household=household, **lookup).count()
    present = existing > seen[fingerprint]
    seen[fingerprint] += 1
    return present


def _add_individual(
    household: Household,
    individual_data: dict,
    business_area: BusinessArea,
    user: User,
    description: str,
) -> tuple[GrievanceTicket, Individual]:
    """Create, approve and close one Add Individual ticket; return it with the individual it created."""
    existing_ids = set(Individual.objects.filter(household=household).values_list("pk", flat=True))
    ticket = GrievanceTicket.objects.create(
        category=GrievanceTicket.CATEGORY_DATA_CHANGE,
        issue_type=GrievanceTicket.ISSUE_TYPE_DATA_CHANGE_ADD_INDIVIDUAL,
        business_area=business_area,
        admin2=household.admin2,
        area=household.village or "",
        description=description,
        created_by=user,
        assigned_to=user,
        assigned_by=user,
        assigned_at=timezone.now(),
        user_modified=timezone.now(),
        status=GrievanceTicket.STATUS_FOR_APPROVAL,
    )
    ticket.programs.add(household.program)
    extras = {
        "issue_type": {
            "add_individual_issue_type_extras": {
                "household": household,
                "individual_data": individual_data,
            }
        }
    }
    AddIndividualService(ticket, extras).save()
    details = ticket.add_individual_ticket_details
    details.approve_status = True
    details.save(update_fields=["approve_status"])
    TicketStatusChangerService(ticket, user).change_status(GrievanceTicket.STATUS_CLOSED)
    log_create(
        GrievanceTicket.ACTIVITY_LOG_MAPPING,
        "business_area",
        user,
        ticket.programs.all(),
        old_object=None,
        new_object=ticket,
    )
    individual = Individual.objects.filter(household=household).exclude(pk__in=existing_ids).get()
    return ticket, individual


def _open_sheet(path: str, sheet_name: str | None) -> Worksheet:
    workbook = openpyxl.load_workbook(path, data_only=True)
    if sheet_name:
        return workbook[sheet_name]
    return workbook.worksheets[0]


def _sheet_columns(
    worksheet: Worksheet, column_aliases: dict[str, str] | None = None, header_row: int = 1
) -> tuple[list, dict]:
    """Header with the file's own names mapped onto expected column names.

    Every alias is looked up against the file's own name, so aliases do not chain and two columns can
    swap names (eg ``hh_unicef_id`` -> ``unicef_id`` and ``unicef_id`` -> ``individual_unicef_id``).
    """
    aliases = {**COLUMN_ALIASES, **(column_aliases or {})}
    raw_headers = [_clean_text(cell.value) if cell.value is not None else None for cell in worksheet[header_row]]
    aligned_headers = [aliases.get(name, name) if name is not None else None for name in raw_headers]
    duplicated = sorted({name for name in aligned_headers if name and aligned_headers.count(name) > 1})
    if duplicated:
        raise ValueError(f"several columns map onto {duplicated}, check column_aliases")
    return aligned_headers, {k: v for k, v in aliases.items() if k in raw_headers}


def _ignored_columns(header: list, core_attributes: dict[str, dict], document_keys: list[str]) -> list[str]:
    known = {
        PROGRAM_NAME_COLUMN,
        HOUSEHOLD_ID_COLUMN,
        MEMBER_ID_COLUMN,
        *core_attributes,
        *(f"{key}{suffix}" for key in document_keys for suffix in (DOCUMENT_NUMBER_SUFFIX, DOCUMENT_ISSUER_SUFFIX)),
    }
    return [column for column in header if column and column not in known and not column.endswith(FLEX_FIELD_SUFFIX)]


def _read_rows(
    worksheet: Worksheet, header: list, program_name: str | None = None, first_data_row: int = 2
) -> Iterator[tuple[int, dict]]:
    for row_number, values in enumerate(
        worksheet.iter_rows(min_row=first_data_row, values_only=True), start=first_data_row
    ):
        if all(v is None or (isinstance(v, str) and not v.strip()) for v in values):
            continue
        row = dict(zip(header, values, strict=False))
        if program_name and not _clean_text(row.get(PROGRAM_NAME_COLUMN) or ""):
            row[PROGRAM_NAME_COLUMN] = program_name
        yield row_number, row


def _append_lines(path: str, lines: list[str]) -> None:
    with open(path, "a", encoding="utf-8") as file:
        file.writelines(f"{line}\n" for line in lines)


def bulk_add_individuals(
    xlsx_path: str,
    business_area_slug: str,
    user_email: str,
    sheet_name: str | None = None,
    description: str = DEFAULT_DESCRIPTION,
    apply: bool = False,
    program_name: str | None = None,
    column_aliases: dict[str, str] | None = None,
    defaults: dict[str, Any] | None = None,
    member_relationships: tuple[str, ...] | None = None,
    default_document_issuer: str | None = None,
    header_row: int = 1,
    first_data_row: int = 2,
    created_ids_path: str | None = None,
) -> dict[str, list]:
    business_area = BusinessArea.objects.get(slug=business_area_slug)
    user = User.objects.get(email=user_email)
    core_attributes = _individual_core_attributes()
    flex_attributes = serialize_flex_attributes()["individuals"]
    worksheet = _open_sheet(xlsx_path, sheet_name)
    header, applied_aliases = _sheet_columns(worksheet, column_aliases, header_row)
    document_keys = _document_type_keys(header, core_attributes)
    ignored_columns = _ignored_columns(header, core_attributes, document_keys)
    countries = _load_countries() if document_keys else {}
    document_types = set(DocumentType.objects.filter(key__in=document_keys).values_list("key", flat=True))

    rows = list(_read_rows(worksheet, header, program_name, first_data_row))
    programs = _load_programs(rows, business_area)
    households, unusable = _load_households(rows, programs)
    members = _load_members(rows, programs)
    problems = _reference_problems(rows, programs, households, unusable, members, member_relationships)
    before = _count_individuals(households)
    seen: Counter = Counter()
    seen_documents: set[tuple] = set()
    created: list[int] = []
    created_ids: list[str] = []
    skipped: list[tuple[int, str]] = []
    failed: list[tuple[int, str]] = []
    warnings: list[tuple[int, str]] = []
    last_details = None

    print(f"file           : {xlsx_path}")
    print(f"sheet          : {worksheet.title}")
    print(f"rows           : header {header_row}, data from {first_data_row}")
    print(f"business area  : {business_area.name}")
    print(f"acting as      : {user.email}")
    print(f"postpone dedup : {business_area.postpone_deduplication}")
    print(f"mode           : {'APPLY' if apply else 'validate only'}")
    print(f"references     : {len(problems)} problem(s)")
    print(f"individuals    : {before} in the listed households")
    if program_name:
        print(f"programme      : {program_name} (where the row gives none)")
    if defaults:
        print(f"defaults       : {defaults}")
    if member_relationships:
        print(f"member must be : {sorted(member_relationships)}")
    if document_keys:
        print(f"documents      : {document_keys} (default issuer {default_document_issuer or '-'})")
    if applied_aliases:
        print(f"column aliases : {applied_aliases}")
    if ignored_columns:
        print(f"ignored columns: {ignored_columns}")
    if not business_area.postpone_deduplication:
        print("WARNING: postpone_deduplication is False - close() queues one dedup task per individual")
    if problems and apply:
        for row_number, detail in problems:
            print(f"    FAIL row {row_number}: {detail}")
        print("  nothing was written - fix the references above, then repeat with apply=True")
        return {
            "created": [],
            "created_ids": [],
            "skipped": [],
            "failed": problems,
            "warnings": [],
            "individuals_before": before,
            "individuals_after": before,
        }

    if apply and created_ids_path:
        # an unwritable path must stop the run before the first individual is created
        _append_lines(created_ids_path, [])

    for row_number, row in rows:
        try:
            program = _resolve_program(row, programs)
            household = _resolve_household(row, program, households, unusable)
            _check_member(row, program, household, members, member_relationships)
            individual_data = _build_individual_data(row, core_attributes, flex_attributes, defaults)
            if _already_present(household, individual_data, seen):
                skipped.append((row_number, f"{individual_data['full_name']} already in {household.unicef_id}"))
                continue
            documents = _build_documents(row, document_keys, countries, default_document_issuer)
            _check_documents(documents, program, document_types, seen_documents)
            if documents:
                individual_data["documents"] = documents
            if individual_data["relationship"] == HEAD:
                warnings.append((row_number, HEAD_WARNING))
            if apply:
                with transaction.atomic():
                    ticket, individual = _add_individual(household, individual_data, business_area, user, description)
                last_details = ticket.add_individual_ticket_details
                created_ids.append(str(individual.unicef_id))
                if created_ids_path:
                    _append_lines(created_ids_path, [created_ids[-1]])
            created.append(row_number)
        except ValueError as error:
            failed.append((row_number, str(error)))
        except Exception as error:  # noqa: BLE001 - one bad row must not stop the run
            failed.append((row_number, f"{type(error).__name__}: {error}"))

    # clear_cache deletes by pattern, so one call wipes the same key set every closed ticket would.
    if last_details is not None:
        clear_cache(last_details, business_area.slug)

    if apply:
        after = _count_individuals(households)
        delta = after - before
        status = "OK" if delta == len(created) else "MISMATCH"
        print(f"\n  individuals: {before} before, {after} after, +{delta} ({status}, {len(created)} rows created)")
    else:
        after = before
        print(f"\n  individuals: {before} before, +{len(created)} to create")
    if created_ids:
        print(f"  new individuals: {created_ids}")
    print(f"  skipped  : {len(skipped)}")
    print(f"  failed   : {len(failed)}")
    print(f"  warnings : {len(warnings)}")
    for row_number, detail in skipped:
        print(f"    SKIP row {row_number}: {detail}")
    for row_number, detail in failed:
        print(f"    FAIL row {row_number}: {detail}")
    for row_number, detail in warnings:
        print(f"    WARN row {row_number}: {detail}")
    if not apply:
        print("  nothing was written - resolve every FAIL, then repeat with apply=True")
    return {
        "created": created,
        "created_ids": created_ids,
        "skipped": skipped,
        "failed": failed,
        "warnings": warnings,
        "individuals_before": before,
        "individuals_after": after,
    }


def _add_individual_ticket(individual: Individual) -> GrievanceTicket | None:
    """Return the closed Add Individual ticket that created this individual, when exactly one matches."""
    tickets = list(
        GrievanceTicket.objects.filter(
            issue_type=GrievanceTicket.ISSUE_TYPE_DATA_CHANGE_ADD_INDIVIDUAL,
            status=GrievanceTicket.STATUS_CLOSED,
            add_individual_ticket_details__household=individual.household,
            add_individual_ticket_details__individual_data__full_name=individual.full_name,
            add_individual_ticket_details__individual_data__birth_date=individual.birth_date.isoformat(),
        )
    )
    return tickets[0] if len(tickets) == 1 else None


def _cascaded_models(individual: Individual) -> set[str]:
    """Models other than the individual and its documents and identities that a hard delete would remove."""
    collector = Collector(using=DEFAULT_DB_ALIAS)
    collector.collect([individual])
    models = set(collector.data) | {queryset.model for queryset in collector.fast_deletes if queryset}
    return {model.__name__ for model in models} - ROLLBACK_CASCADE_ALLOWED


def _rollback_problem(individual: Individual | None) -> str | None:
    if individual is None:
        return "not found"
    if individual.household is None:
        return "has no household"
    if individual.household.head_of_household_id == individual.pk:
        return "head of household"
    if _add_individual_ticket(individual) is None:
        return "no closed Add Individual ticket"
    cascaded = _cascaded_models(individual)
    if cascaded:
        return f"would also delete {', '.join(sorted(cascaded))}"
    return None


def rollback_individuals(business_area_slug: str, unicef_ids: list[str], apply: bool = False) -> list[str]:
    """Hard delete individuals created by ``bulk_add_individuals``, with their documents and tickets.

    Each id must be a non-head member of a household, created by exactly one closed Add Individual ticket
    (same household, full name and birth date), and referenced by nothing but its own documents and
    identities; otherwise nothing is deleted. The household size goes down by one per individual and its
    composition is recalculated.
    """
    individuals = {
        str(individual.unicef_id): individual
        for individual in Individual.all_objects.filter(
            business_area__slug=business_area_slug, unicef_id__in=unicef_ids
        ).select_related("household")
    }
    problems = [
        f"{unicef_id}: {problem}"
        for unicef_id in unicef_ids
        if (problem := _rollback_problem(individuals.get(unicef_id)))
    ]
    if problems:
        raise ValueError(f"nothing deleted, {'; '.join(problems)}")
    if apply:
        with transaction.atomic():
            for unicef_id in unicef_ids:
                individual = individuals[unicef_id]
                household = individual.household
                ticket = _add_individual_ticket(individual)
                individual.delete(soft=False)
                ticket.delete()
                Household.all_objects.filter(pk=household.pk, size__gt=0).update(size=F("size") - 1)
                recalculate_data(household)
    print(f"{'deleted' if apply else 'would delete'}: {unicef_ids}")
    return list(unicef_ids)
