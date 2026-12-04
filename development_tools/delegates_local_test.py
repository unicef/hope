"""Local-only: seed people for bulk_add_delegates and write a dummy delegates xlsx shaped like the AFG file.

Run after `make initdemo`:
    set -a; source .envrc; set +a; uv run python manage.py shell < development_tools/delegates_local_test.py
"""

from datetime import date

import openpyxl

from extras.test_utils.factories import HouseholdFactory
from hope.models import BusinessArea, Individual, Program, RegistrationDataImport

PROGRAM_NAME = "Initial_Program_People (sw)"
OUTPUT = "development_tools/delegates_dummy.xlsx"
TARGET_NAMES = ("Delegate Target A", "Delegate Target B", "Delegate Target C")

business_area = BusinessArea.objects.get(slug="afghanistan")
program = Program.objects.get(name=PROGRAM_NAME, business_area=business_area)
# reuse the merged initdemo import: the factory's own RDI name clashes with demo data
rdi = RegistrationDataImport.objects.get(program=program, name="Test people merge")

targets = []
for name in TARGET_NAMES:
    person = Individual.objects.filter(program=program, full_name=name).first()
    if person is None:
        household = HouseholdFactory(program=program, business_area=business_area, size=1, registration_data_import=rdi)
        person = household.head_of_household
        person.full_name = name
        person.save(update_fields=["full_name"])
        person.refresh_from_db()
    targets.append(person)

# person whose household already has an alternate collector in initdemo data
with_alternate = Individual.objects.get(program=program, unicef_id="IND-26-0000.0001")

header = (
    "Program",
    "HOPE INDIVIDUAL ID",
    "pp_full_name_i_c",
    "Alternative Collector Father Name",
    "pp_relationship_i_c",
    "pp_gender_i_c",
    "pp_national_id_no_i_c",
    "pp_age",
    "pp_birth_date_i_c",
    "pp_estimated_birth_date_i_c",
)
labels = (
    "Program",
    "HOPE ID",
    "Alternative Collector Name",
    "Alternative Collector Father Name",
    "Relationship to head of household - SELECT_ONE - required",
    "Gender",
    "Alternative collector National ID Number",
    "Alternative collector age",
    "DOB",
    "Esimated Date of Birth",
)
rows = [
    # happy path, every column filled
    (
        PROGRAM_NAME,
        targets[0].unicef_id,
        "Ahmad Wali",
        "Mohammad Wali",
        "NON_BENEFICIARY",
        "MALE",
        "1400-0101-12345",
        45,
        date(1980, 1, 2),
        False,
    ),
    # happy path, no national id, estimated birth date
    (
        PROGRAM_NAME,
        targets[1].unicef_id,
        "Fatima Noori",
        "Abdul Noori",
        "NON_BENEFICIARY",
        "FEMALE",
        None,
        38,
        date(1987, 6, 1),
        True,
    ),
    # same delegate twice in the file: second row must be skipped
    (
        PROGRAM_NAME,
        targets[1].unicef_id,
        "Fatima Noori",
        "Abdul Noori",
        "NON_BENEFICIARY",
        "FEMALE",
        None,
        38,
        date(1987, 6, 1),
        True,
    ),
    # household already has an alternate collector: must fail
    (
        PROGRAM_NAME,
        with_alternate.unicef_id,
        "Karim Zadran",
        "Gul Zadran",
        "NON_BENEFICIARY",
        "MALE",
        None,
        50,
        date(1975, 3, 3),
        False,
    ),
    # unknown person: must fail
    (
        PROGRAM_NAME,
        "IND-00-0000.0000",
        "Nobody Known",
        "Nobody",
        "NON_BENEFICIARY",
        "MALE",
        None,
        30,
        date(1995, 1, 1),
        False,
    ),
    # missing gender: must fail
    (
        PROGRAM_NAME,
        targets[2].unicef_id,
        "Hamid Safi",
        "Rahim Safi",
        "NON_BENEFICIARY",
        None,
        None,
        40,
        date(1985, 5, 5),
        False,
    ),
]

workbook = openpyxl.Workbook()
worksheet = workbook.active
worksheet.append(header)
worksheet.append(labels)
for row in rows:
    worksheet.append(row)
workbook.save(OUTPUT)
