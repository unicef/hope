"""Add delegates (external alternate collectors) in people programmes from an xlsx list.

Each row names an existing person by ``HOPE INDIVIDUAL ID`` and carries the delegate's own data in
``pp_*_i_c`` columns. The delegate is created as a NON_BENEFICIARY individual without a household and
becomes the ALTERNATE collector of the person's household. A row fails when the household already has an
alternate collector, and is skipped when that alternate is this delegate (same full name and birth date),
so an interrupted run can be repeated.

Deduplication is not queued and no notifications are sent.

Run from Django shell, validating first:
    from hope.one_time_scripts.bulk_add_delegates import bulk_add_delegates
    bulk_add_delegates("/tmp/delegates.xlsx", "afghanistan", ["CBS", "ECE"], "service.account@unicef.org")
    bulk_add_delegates("/tmp/delegates.xlsx", "afghanistan", ["CBS", "ECE"], "service.account@unicef.org", apply=True)
"""

from django.db import transaction
from django.utils import timezone

from hope.apps.grievance.services.data_change.utils import update_es
from hope.apps.household.const import NON_BENEFICIARY, ROLE_ALTERNATE
from hope.models import BusinessArea, Individual, IndividualRoleInHousehold, User, log_create
from hope.models.utils import MergeStatusModel
from hope.one_time_scripts.bulk_add_individuals import (
    _clean_text,
    _coerce_core_value,
    _individual_core_attributes,
    _open_sheet,
    _read_rows,
    _validate_model_choices,
)

PERSON_ID_COLUMN = "HOPE INDIVIDUAL ID"
PEOPLE_PREFIX = "pp_"
REQUIRED_FIELDS = ("full_name", "sex", "birth_date")


def _build_delegate_data(row: dict, core_attributes: dict[str, dict]) -> dict:
    data = {
        core_attributes[column]["name"]: _coerce_core_value(core_attributes[column], value)
        for column, value in row.items()
        if column in core_attributes and value not in (None, "")
    }
    missing = [name for name in REQUIRED_FIELDS if not data.get(name)]
    if missing:
        raise ValueError(f"missing required {', '.join(missing)}")
    _validate_model_choices(data)
    # a delegate is always NON_BENEFICIARY, whatever the file says
    data["relationship"] = NON_BENEFICIARY
    return data


def _find_person(unicef_id: str, business_area: BusinessArea, program_names: list[str]) -> Individual:
    people = list(
        Individual.objects.filter(
            unicef_id=unicef_id,
            business_area=business_area,
            program__name__in=program_names,
            household__isnull=False,
        ).select_related("household", "program")
    )
    if not people:
        raise ValueError(f"individual {unicef_id} not found in {', '.join(program_names)}")
    if len(people) > 1:
        names = ", ".join(sorted(person.program.name for person in people))
        raise ValueError(f"individual {unicef_id} found in several programmes: {names}")
    return people[0]


def _is_already_delegate(alternate: IndividualRoleInHousehold, data: dict) -> bool:
    return (alternate.individual.full_name, alternate.individual.birth_date) == (data["full_name"], data["birth_date"])


def _create_delegate(person: Individual, data: dict, user: User) -> Individual:
    household = person.household
    now = timezone.now()
    delegate = Individual.objects.create(
        household=None,
        first_registration_date=now,
        last_registration_date=now,
        business_area=person.business_area,
        program=person.program,
        rdi_merge_status=MergeStatusModel.MERGED,
        registration_data_import=household.registration_data_import,
        **data,
    )
    IndividualRoleInHousehold.objects.create(
        household=household,
        individual=delegate,
        role=ROLE_ALTERNATE,
        rdi_merge_status=MergeStatusModel.MERGED,
    )
    log_create(Individual.ACTIVITY_LOG_MAPPING, "business_area", user, person.program, new_object=delegate)
    transaction.on_commit(lambda: update_es(delegate))
    return delegate


def bulk_add_delegates(
    xlsx_path: str,
    business_area_slug: str,
    program_names: list[str],
    user_email: str,
    apply: bool = False,
) -> dict[str, list]:
    business_area = BusinessArea.objects.get(slug=business_area_slug)
    user = User.objects.get(email=user_email)
    core_attributes = _individual_core_attributes()
    worksheet = _open_sheet(xlsx_path, None)
    header = [
        _clean_text(cell.value).removeprefix(PEOPLE_PREFIX) if cell.value is not None else None for cell in worksheet[1]
    ]
    ignored_columns = [column for column in header if column and column not in {PERSON_ID_COLUMN, *core_attributes}]
    created: list[int] = []
    skipped: list[tuple[int, str]] = []
    failed: list[tuple[int, str]] = []

    for row_number, row in _read_rows(worksheet, header):
        try:
            person = _find_person(_clean_text(row.get(PERSON_ID_COLUMN) or ""), business_area, program_names)
            data = _build_delegate_data(row, core_attributes)
            alternate = (
                IndividualRoleInHousehold.all_objects.filter(household=person.household, role=ROLE_ALTERNATE)
                .select_related("individual")
                .first()
            )
            if alternate and _is_already_delegate(alternate, data):
                skipped.append((row_number, f"{data['full_name']} already delegate for {person.unicef_id}"))
                continue
            if alternate:
                raise ValueError(
                    f"household {person.household.unicef_id} already has alternate collector "
                    f"{alternate.individual.unicef_id}"
                )
            if apply:
                with transaction.atomic():
                    _create_delegate(person, data, user)
            created.append(row_number)
        except Exception as error:  # noqa: BLE001 - one bad row must not stop the run
            failed.append((row_number, str(error)))

    print(f"mode     : {'APPLY' if apply else 'validate only'}")
    print(f"ignored  : {ignored_columns}")
    print(f"created  : {len(created)}")
    print(f"skipped  : {len(skipped)}")
    print(f"failed   : {len(failed)}")
    for row_number, detail in skipped:
        print(f"    SKIP row {row_number}: {detail}")
    for row_number, detail in failed:
        print(f"    FAIL row {row_number}: {detail}")
    if not apply:
        print("  nothing was written - resolve every FAIL, then repeat with apply=True")
    return {"created": created, "skipped": skipped, "failed": failed, "ignored_columns": ignored_columns}
