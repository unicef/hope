"""Local-only: seed households for bulk_add_individuals and write dummy xlsx files shaped like the Egypt newborns file.

Run after `make initdemo` (repeatable: households are found again by their head's name):
    set -a; source .envrc; set +a; uv run python manage.py shell < development_tools/newborns_local_test.py

Writes:
- development_tools/newborns_local.xlsx      every row should be created
- development_tools/newborns_local_bad.xlsx  every row should fail (validate only)

Then, in `uv run python manage.py shell`:
    from hope.one_time_scripts.bulk_add_individuals import bulk_add_individuals
    options = dict(
        program_name="Test Program",
        column_aliases={"hh_unicef_id": "unicef_id", "unicef_id": "individual_unicef_id"},
        defaults={"relationship": "SON_DAUGHTER"},
        member_relationships=("HEAD", "WIFE_HUSBAND"),
        default_document_issuer="EGY",
    )
    bulk_add_individuals("development_tools/newborns_local.xlsx", "afghanistan", "root@root.com", **options)
    bulk_add_individuals("development_tools/newborns_local.xlsx", "afghanistan", "root@root.com", apply=True, **options)
    bulk_add_individuals("development_tools/newborns_local_bad.xlsx", "afghanistan", "root@root.com", **options)
"""

from datetime import date

import openpyxl

from extras.test_utils.factories import HouseholdFactory, IndividualFactory
from hope.models import BusinessArea, Household, Program, RegistrationDataImport

PROGRAM_NAME = "Test Program"
OUTPUT = "development_tools/newborns_local.xlsx"
OUTPUT_BAD = "development_tools/newborns_local_bad.xlsx"
HEADER = (
    "hh_unicef_id",
    "unicef_id",
    "national_id_no_i_c",
    "national_id_issuer_i_c",
    "full_name_i_c",
    "gender_i_c",
    "birth_date_i_c",
)

business_area = BusinessArea.objects.get(slug="afghanistan")
program = Program.objects.get(name=PROGRAM_NAME, business_area=business_area)
# reuse a merged initdemo import: the factory's own RDI name clashes with demo data
rdi = RegistrationDataImport.objects.get(program=program, name="RDI 11")


def family(index: int, with_spouse: bool = False, with_sibling: bool = False):
    """Household whose head is HEAD, found again by the head's name on a repeated run."""
    head_name = f"Newborn Test Head {index}"
    household = Household.objects.filter(program=program, head_of_household__full_name=head_name).first()
    if household is None:
        household = HouseholdFactory(program=program, business_area=business_area, size=1, registration_data_import=rdi)
        head = household.head_of_household
        head.full_name = head_name
        head.relationship = "HEAD"
        head.save(update_fields=["full_name", "relationship"])
    members = {"head": household.head_of_household}
    for key, relationship, wanted in (
        ("spouse", "WIFE_HUSBAND", with_spouse),
        ("sibling", "BROTHER_SISTER", with_sibling),
    ):
        if not wanted:
            continue
        name = f"Newborn Test {key.title()} {index}"
        member = household.individuals.filter(full_name=name).first() or IndividualFactory(
            household=household,
            program=program,
            business_area=business_area,
            registration_data_import=rdi,
            full_name=name,
            relationship=relationship,
        )
        members[key] = member
    household.refresh_from_db()
    return household, members


hh1, m1 = family(1, with_spouse=True)
hh2, m2 = family(2)
hh3, m3 = family(3, with_spouse=True, with_sibling=True)

good_rows = [
    # head listed, National ID starting with P
    (hh1.unicef_id, m1["head"].unicef_id, "P9000001", "EGY", "Local Newborn One", "MALE", date(2026, 10, 1)),
    # spouse listed, numeric National ID starting with 555, issuer left to the default
    (hh1.unicef_id, m1["spouse"].unicef_id, 55590000000002, None, "Local Newborn Two", "FEMALE", date(2026, 10, 1)),
    # no National ID
    (hh2.unicef_id, m2["head"].unicef_id, None, None, "Local Newborn Three", "FEMALE", date(2026, 11, 15)),
    # text date, day first; issuer given as a name
    (hh3.unicef_id, m3["spouse"].unicef_id, "P9000004", "Egypt", "Local Newborn Four", "MALE", "20/11/2026"),
]
bad_rows = [
    # member is neither head nor spouse
    (hh3.unicef_id, m3["sibling"].unicef_id, None, None, "Bad Newborn Sibling", "MALE", date(2026, 10, 1)),
    # member belongs to another household
    (hh2.unicef_id, m1["head"].unicef_id, None, None, "Bad Newborn Wrong Hh", "MALE", date(2026, 10, 1)),
    # household does not exist
    ("HH-00-0000.0000", m1["head"].unicef_id, None, None, "Bad Newborn No Hh", "MALE", date(2026, 10, 1)),
]


def write(path: str, rows: list[tuple]) -> None:
    workbook = openpyxl.Workbook()
    worksheet = workbook.active
    worksheet.append(list(HEADER))
    for row in rows:
        worksheet.append(list(row))
    workbook.save(path)


write(OUTPUT, good_rows)
write(OUTPUT_BAD, bad_rows)
for _household, _members in ((hh1, m1), (hh2, m2), (hh3, m3)):
    pass
