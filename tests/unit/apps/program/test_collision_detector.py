from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID

import pytest

from extras.test_utils.factories import (
    BiometricDeduplicationEngineSimilarityPairFactory,
    BusinessAreaFactory,
    DocumentFactory,
    DocumentTypeFactory,
    FlexibleAttributeForPDUFactory,
    HouseholdFactory,
    IndividualFactory,
    IndividualRoleInHouseholdFactory,
    PendingDocumentFactory,
    PendingHouseholdFactory,
    PendingIndividualFactory,
    ProgramFactory,
)
from hope.apps.household.const import (
    DUPLICATE,
    FEMALE,
    MALE,
    REMOVED_BY_COLLISION,
    ROLE_PRIMARY,
)
from hope.apps.program.collision_detectors import (
    AbstractCollisionDetector,
    IdentificationKeyCollisionDetector,
    NoopCollisionDetector,
)
from hope.models import (
    Account,
    AccountType,
    Area,
    AreaType,
    BiometricDedupeSimilarityPair,
    Country,
    Currency,
    Document,
    DocumentType,
    FlexibleAttribute,
    Household,
    Individual,
    IndividualIdentity,
    IndividualRoleInHousehold,
    Program,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def poland() -> Country:
    return Country.objects.create(name="Poland", iso_code2="PL", iso_code3="POL", iso_num="616")


@pytest.fixture
def germany() -> Country:
    return Country.objects.create(name="Germany", iso_code2="DE", iso_code3="DEU", iso_num="276")


@pytest.fixture
def program(poland: Country, germany: Country) -> Program:
    business_area = BusinessAreaFactory(name="Afghanistan", slug="afghanistan")
    business_area.countries.add(poland, germany)

    return ProgramFactory(
        name="Test Program for Household",
        status=Program.ACTIVE,
        business_area=business_area,
    )


@pytest.fixture
def admin1(state: AreaType) -> Area:
    return Area.objects.create(name="Kabul", area_type=state, p_code="AF11")


@pytest.fixture
def admin2(district: AreaType) -> Area:
    return Area.objects.create(name="Kabul1", area_type=district, p_code="AF1115")


@pytest.fixture
def state(poland: Country) -> AreaType:
    return AreaType.objects.create(name="State", country=poland)


@pytest.fixture
def district(poland: Country, state: AreaType) -> AreaType:
    return AreaType.objects.create(name="District", parent=state, country=poland)


@pytest.fixture
def account_type() -> AccountType:
    return AccountType.objects.create(key="bank_account", label="Bank Account")


@pytest.fixture
def source_household(program: Program, admin1: Area, account_type: AccountType) -> tuple[Household, Individual]:
    ind = IndividualFactory(
        unicef_id="IND-00-0000.0011",
        rdi_merge_status="PENDING",
        business_area=program.business_area,
        program=program,
        sex=MALE,
        phone_no="+48555444333",
        identification_key="IND-KEY-002",
        flex_fields={"muac": 0},
    )
    household = HouseholdFactory(
        unicef_id="HH-20-0000.0002",
        rdi_merge_status="PENDING",
        business_area=program.business_area,
        program=program,
        admin1=admin1,
        size=954,
        returnee=True,
        identification_key="SAME-KEY-001",
        flex_fields={"eggs": "SOURCE"},
        head_of_household=ind,
    )
    ind.household = household
    ind.save()

    Account.objects.create(
        individual=ind,
        number="ACC-123456",
        rdi_merge_status=Individual.MERGED,
        account_type=account_type,
    )

    return (household, ind)


@pytest.fixture
def destination_household(program: Program, admin1: Area, account_type: AccountType) -> tuple[Household, Individual]:
    ind = IndividualFactory(
        unicef_id="IND-00-0000.2001",
        rdi_merge_status="MERGED",
        business_area=program.business_area,
        program=program,
        sex=MALE,
        phone_no="+48111222333",
        full_name="Destination Individual",
        given_name="Destination",
        family_name="Individual",
        identification_key="IND-KEY-001",
        flex_fields={"muac": 10},
    )
    household = HouseholdFactory(
        unicef_id="HH-20-0000.2002",
        rdi_merge_status="MERGED",
        business_area=program.business_area,
        program=program,
        admin1=admin1,
        size=3,
        returnee=False,
        address="Destination Address",
        identification_key="SAME-KEY-001",
        flex_fields={"eggs": "DESTINATION"},
        head_of_household=ind,
    )
    ind.household = household
    ind.save()

    IndividualFactory(
        household=household,
        unicef_id="IND-00-0000.00134",
        rdi_merge_status="MERGED",
        business_area=program.business_area,
        program=program,
        sex=MALE,
        phone_no="+48123123123",
        identification_key="IND-KEY-002",
    )

    Account.objects.create(
        individual=ind,
        number="999",
        rdi_merge_status=Individual.MERGED,
        account_type=account_type,
    )

    return (household, ind)


def test_update_individual_identities_with_fixture_households(
    source_household: tuple[Household, Individual],
    destination_household: tuple[Household, Individual],
    poland: Country,
    program: Program,
) -> None:
    """Test that identities are transferred from source to destination individual and old ones are deleted."""
    source_individual = source_household[1]
    destination_individual = destination_household[1]

    from hope.models import Partner

    partner = Partner.objects.create(name="Test Partner")

    IndividualIdentity.objects.create(
        individual=source_individual,
        partner=partner,
        country=poland,
        number="SOURCE-ID-123",
    )

    IndividualIdentity.objects.create(
        individual=source_individual,
        partner=partner,
        country=poland,
        number="SOURCE-ID-456",
    )

    dest_identity = IndividualIdentity.objects.create(
        individual=destination_individual,
        partner=partner,
        country=poland,
        number="DEST-ID-789",
    )

    program.collision_detector = IdentificationKeyCollisionDetector
    program.save()

    detector = IdentificationKeyCollisionDetector(program)
    detector._update_individual_identities(destination_individual, source_individual)

    assert not IndividualIdentity.objects.filter(id=dest_identity.id).exists()

    transferred_identities = IndividualIdentity.objects.filter(individual=destination_individual)
    assert transferred_identities.count() == 2

    identity_numbers = set(transferred_identities.values_list("number", flat=True))
    assert "SOURCE-ID-123" in identity_numbers
    assert "SOURCE-ID-456" in identity_numbers

    for identity in transferred_identities:
        assert identity.partner == partner
        assert identity.country == poland


def test_update_documents_with_fixture_households(
    source_household: tuple[Household, Individual],
    destination_household: tuple[Household, Individual],
    poland: Country,
    program: Program,
) -> None:
    """Test that documents are transferred from source to destination, preserving statuses for matching docs."""
    source_individual = source_household[1]
    destination_individual = destination_household[1]

    doc_type_national_id = DocumentType.objects.create(label="National ID", key="national_id")

    doc_type_passport = DocumentType.objects.create(label="Passport", key="passport")

    Document.objects.create(
        individual=source_individual,
        document_number="DOC-123",
        type=doc_type_national_id,
        program=program,
        country=poland,
        status=Document.STATUS_PENDING,
    )

    Document.objects.create(
        individual=source_individual,
        document_number="DOC-456",
        type=doc_type_passport,
        program=program,
        country=poland,
        status=Document.STATUS_PENDING,
    )

    dest_doc1 = Document.objects.create(
        individual=destination_individual,
        document_number="DOC-123",
        type=doc_type_national_id,
        program=program,
        country=poland,
        status=Document.STATUS_INVALID,
    )

    dest_doc2 = Document.objects.create(
        individual=destination_individual,
        document_number="DOC-789",
        type=doc_type_passport,
        program=program,
        country=poland,
        status=Document.STATUS_NEED_INVESTIGATION,
    )

    detector = IdentificationKeyCollisionDetector(program)
    detector._update_documents(destination_individual, source_individual)

    assert not Document.objects.filter(id=dest_doc1.id).exists()
    assert not Document.objects.filter(id=dest_doc2.id).exists()

    transferred_docs = Document.objects.filter(individual=destination_individual)

    assert transferred_docs.count() == 2

    transferred_doc1 = Document.objects.get(individual=destination_individual, document_number="DOC-123")
    transferred_doc2 = Document.objects.get(individual=destination_individual, document_number="DOC-456")

    assert transferred_doc1.status == Document.STATUS_INVALID

    assert transferred_doc2.status == Document.STATUS_PENDING

    assert transferred_doc1.type == doc_type_national_id
    assert transferred_doc1.country == poland
    assert transferred_doc1.program == program

    assert transferred_doc2.type == doc_type_passport
    assert transferred_doc2.country == poland
    assert transferred_doc2.program == program

    assert transferred_doc1.individual == destination_individual
    assert transferred_doc2.individual == destination_individual

    assert transferred_doc1.rdi_merge_status == Individual.MERGED
    assert transferred_doc2.rdi_merge_status == Individual.MERGED


def test_update_individual_with_fixture_households(
    source_household: tuple[Household, Individual],
    destination_household: tuple[Household, Individual],
    poland: Country,
    program: Program,
) -> None:
    source_individual = source_household[1]
    destination_individual = (
        destination_household[0].individuals(manager="all_objects").get(unicef_id="IND-00-0000.00134")
    )

    source_individual.full_name = "Source Full Name"
    source_individual.given_name = "Source"
    source_individual.middle_name = "Middle"
    source_individual.family_name = "Name"
    source_individual.marital_status = "MARRIED"
    source_individual.work_status = "YES"
    source_individual.email = "source@example.com"
    source_individual.save()

    destination_original_id = destination_individual.id
    destination_original_unicef_id = destination_individual.unicef_id
    destination_original_household_id = destination_individual.household_id

    detector = IdentificationKeyCollisionDetector(program)
    detector._update_individual(destination_individual, source_individual)

    destination_individual.refresh_from_db()

    assert destination_individual.full_name == "Source Full Name"
    assert destination_individual.given_name == "Source"
    assert destination_individual.middle_name == "Middle"
    assert destination_individual.family_name == "Name"
    assert destination_individual.marital_status == "MARRIED"
    assert destination_individual.work_status == "YES"
    assert destination_individual.email == "source@example.com"

    assert destination_individual.id == destination_original_id
    assert destination_individual.unicef_id == destination_original_unicef_id
    assert destination_individual.household_id == destination_original_household_id


def test_update_household_with_fixture_households(
    source_household: tuple[Household, Individual],
    destination_household: tuple[Household, Individual],
    program: Program,
) -> None:
    source_household_obj = source_household[0]
    destination_household_obj = destination_household[0]
    head_of_household = destination_household[1]

    # Save original values that should be preserved
    destination_original_id = destination_household_obj.id
    destination_original_unicef_id = destination_household_obj.unicef_id
    destination_original_program_id = destination_household_obj.program_id
    destination_original_rdi_status = destination_household_obj.rdi_merge_status

    # Modify source household data
    source_household_obj.size = 100
    source_household_obj.address = "Modified Source Address"
    source_household_obj.returnee = True
    source_household_obj.flex_fields = {"eggs": "MODIFIED_SOURCE"}
    source_household_obj.save()

    # Execute the update household method
    detector = IdentificationKeyCollisionDetector(program)
    detector._update_household(destination_household_obj, source_household_obj, head_of_household)

    # Refresh the destination household from DB
    destination_household_obj.refresh_from_db()

    # Verify fields were updated
    assert destination_household_obj.size == 100
    assert destination_household_obj.address == "Modified Source Address"
    assert destination_household_obj.returnee is True
    assert destination_household_obj.flex_fields.get("eggs") == "MODIFIED_SOURCE"

    # Verify excluded fields weren't modified
    assert destination_household_obj.id == destination_original_id
    assert destination_household_obj.unicef_id == destination_original_unicef_id
    assert destination_household_obj.program_id == destination_original_program_id
    assert destination_household_obj.rdi_merge_status == destination_original_rdi_status

    # Verify head of household relationship was maintained
    assert destination_household_obj.head_of_household == head_of_household


@pytest.fixture
def source_household_on_active_syp(source_household: tuple[Household, Individual], currency_syp: Currency) -> Household:
    household = source_household[0]
    household.currency = currency_syp
    household.save(update_fields=["currency"])
    return household


@pytest.fixture
def destination_household_on_deprecated_syp(
    destination_household: tuple[Household, Individual], currency_syp_deprecated: Currency
) -> Household:
    household = destination_household[0]
    household.currency = currency_syp_deprecated
    household.save(update_fields=["currency"])
    return household


def test_update_household_moves_the_merged_household_onto_the_active_currency(
    source_household_on_active_syp: Household,
    destination_household_on_deprecated_syp: Household,
    currency_syp: Currency,
    program: Program,
    django_assert_num_queries,
) -> None:
    # An import is authoritative for the whole household, so unlike a Payment Plan update the
    # merge does not keep the deprecated row when the imported code is the same.
    detector = IdentificationKeyCollisionDetector(program)

    with django_assert_num_queries(92):
        detector.update_household(source_household_on_active_syp)

    destination_household_on_deprecated_syp.refresh_from_db()
    assert destination_household_on_deprecated_syp.currency == currency_syp


def test_update_household_collision(
    source_household: tuple[Household, Individual],
    destination_household: tuple[Household, Individual],
    poland: Country,
    program: Program,
) -> None:
    source_household_obj = source_household[0]
    destination_household_obj = destination_household[0]
    source_individual = source_household[1]
    head_of_household_identification_key = source_individual.identification_key
    individual_to_keep_and_update = Individual.all_objects.get(
        household=destination_household_obj, identification_key="IND-KEY-002"
    )

    primary_collector_identification_key = source_individual.identification_key

    additional_household = HouseholdFactory(
        unicef_id="HH-20-0000.9999",
        business_area=program.business_area,
        program=program,
        rdi_merge_status="PENDING",
    )

    additional_individual = IndividualFactory(
        household=additional_household,
        unicef_id="IND-00-0000.9999",
        business_area=program.business_area,
        program=program,
        sex=FEMALE,
        phone_no="+48999888777",
        full_name="Additional Individual",
        given_name="Additional",
        family_name="Individual",
        identification_key="IND-KEY-999",
        rdi_merge_status="PENDING",
    )

    additional_individual.household = source_household_obj
    additional_individual.save()

    IndividualRoleInHousehold.objects.create(
        individual=additional_individual,
        household=source_household_obj,
        role="ALTERNATE",
    )

    source_household_obj.head_of_household = source_individual
    source_household_obj.save()
    source_household_obj.flex_fields = {"custom_field": "Source Value"}
    source_household_obj.save()

    destination_original_id = destination_household_obj.id
    destination_original_unicef_id = destination_household_obj.unicef_id
    additional_individual_key = additional_individual.identification_key

    program.collision_detector = IdentificationKeyCollisionDetector
    program.save()

    detector = IdentificationKeyCollisionDetector(program)
    detector.initialize()

    collision_id = detector.detect_collision(source_household_obj)
    assert collision_id == str(destination_household_obj.id)

    detector.update_household(source_household_obj)

    destination_household_obj = Household.objects.get(id=destination_original_id)

    additional_individual = Individual.objects.get(identification_key=additional_individual_key)

    # 2 accounts exist: one from source (active), one from withdrawn individual (deactivated)
    assert Account.all_objects.count() == 2
    # The source account is active
    source_account = Account.objects.get(number="ACC-123456")
    assert source_account.active is True
    # The withdrawn individual's account is deactivated
    withdrawn_account = Account.objects.get(number="999")
    assert withdrawn_account.active is False

    assert destination_household_obj.id == destination_original_id
    assert destination_household_obj.unicef_id == destination_original_unicef_id

    assert (
        destination_household_obj.head_of_household.id
        == Individual.objects.get(identification_key=head_of_household_identification_key).id
    )

    assert "custom_field" in destination_household_obj.flex_fields
    assert destination_household_obj.flex_fields["custom_field"] == "Source Value"

    assert additional_individual.household_id == destination_household_obj.id

    roles = IndividualRoleInHousehold.objects.filter(household=destination_household_obj)
    assert roles.filter(role="PRIMARY").exists()
    assert roles.get(role="PRIMARY").individual.identification_key == primary_collector_identification_key
    assert roles.filter(role="ALTERNATE").exists()
    assert roles.get(role="ALTERNATE").individual.identification_key == additional_individual.identification_key

    assert Individual.objects.filter(id=individual_to_keep_and_update.id).exists()


def test_collision_withdraws_removed_individual_instead_of_deleting(
    program: Program,
    admin1: Area,
) -> None:
    individual_to_remove = IndividualFactory(
        unicef_id="IND-DEST-002",
        rdi_merge_status="MERGED",
        business_area=program.business_area,
        program=program,
        sex=FEMALE,
        identification_key="IND-KEY-TO-REMOVE",
        relationship="WIFE_HUSBAND",
    )
    destination_household = HouseholdFactory(
        unicef_id="HH-DEST-001",
        rdi_merge_status="MERGED",
        business_area=program.business_area,
        program=program,
        admin1=admin1,
        identification_key="COLLISION-KEY-001",
        head_of_household=individual_to_remove,
    )
    individual_to_remove.household = destination_household
    individual_to_remove.save()

    IndividualFactory(
        household=destination_household,
        unicef_id="IND-DEST-001",
        rdi_merge_status="MERGED",
        business_area=program.business_area,
        program=program,
        sex=MALE,
        identification_key="IND-KEY-001",
        relationship="HEAD",
    )

    assert individual_to_remove.identification_key == "IND-KEY-TO-REMOVE"
    original_relationship = individual_to_remove.relationship

    source_individual = IndividualFactory(
        unicef_id="IND-SRC-001",
        rdi_merge_status="PENDING",
        business_area=program.business_area,
        program=program,
        sex=MALE,
        identification_key="IND-KEY-001",
    )
    source_household = HouseholdFactory(
        unicef_id="HH-SRC-001",
        rdi_merge_status="PENDING",
        business_area=program.business_area,
        program=program,
        admin1=admin1,
        identification_key="COLLISION-KEY-001",
        head_of_household=source_individual,
    )
    source_individual.household = source_household
    source_individual.save()

    program.collision_detector = IdentificationKeyCollisionDetector
    program.save()

    detector = IdentificationKeyCollisionDetector(program)
    detector.initialize()

    collision_id = detector.detect_collision(source_household)
    assert collision_id == str(destination_household.id)

    detector.update_household(source_household)

    individual_to_remove.refresh_from_db()
    assert Individual.all_objects.filter(id=individual_to_remove.id).exists(), (
        "Individual should NOT be deleted, only withdrawn"
    )

    assert individual_to_remove.relationship == REMOVED_BY_COLLISION

    assert "removed_by_collision_detector" in individual_to_remove.internal_data
    collision_data = individual_to_remove.internal_data["removed_by_collision_detector"]
    assert collision_data["previous_relationship"] == original_relationship
    assert "PRIMARY" in collision_data["previous_roles"]
    assert collision_data["was_head_of_household"] is True

    assert individual_to_remove.withdrawn is True
    assert individual_to_remove.withdrawn_date is not None

    assert individual_to_remove.household_id == destination_household.id

    assert not IndividualRoleInHousehold.objects.filter(
        individual=individual_to_remove, household=destination_household
    ).exists()


def test_collision_skips_withdraw_if_individual_already_withdrawn(
    program: Program,
    admin1: Area,
) -> None:
    from django.utils import timezone

    already_withdrawn_individual = IndividualFactory(
        unicef_id="IND-DEST-004",
        rdi_merge_status="MERGED",
        business_area=program.business_area,
        program=program,
        sex=FEMALE,
        identification_key="IND-KEY-ALREADY-WITHDRAWN",
        relationship="WIFE_HUSBAND",
    )
    destination_household = HouseholdFactory(
        unicef_id="HH-DEST-002",
        rdi_merge_status="MERGED",
        business_area=program.business_area,
        program=program,
        admin1=admin1,
        identification_key="COLLISION-KEY-002",
        head_of_household=already_withdrawn_individual,
    )
    already_withdrawn_individual.household = destination_household
    already_withdrawn_individual.save()

    IndividualFactory(
        household=destination_household,
        unicef_id="IND-DEST-003",
        rdi_merge_status="MERGED",
        business_area=program.business_area,
        program=program,
        sex=MALE,
        identification_key="IND-KEY-003",
        relationship="HEAD",
    )

    assert already_withdrawn_individual.identification_key == "IND-KEY-ALREADY-WITHDRAWN"
    original_relationship = already_withdrawn_individual.relationship

    original_withdrawn_date = timezone.now() - timezone.timedelta(days=30)
    already_withdrawn_individual.withdrawn = True
    already_withdrawn_individual.withdrawn_date = original_withdrawn_date
    already_withdrawn_individual.save()

    source_individual = IndividualFactory(
        unicef_id="IND-SRC-003",
        rdi_merge_status="PENDING",
        business_area=program.business_area,
        program=program,
        sex=MALE,
        identification_key="IND-KEY-003",
    )
    source_household = HouseholdFactory(
        unicef_id="HH-SRC-002",
        rdi_merge_status="PENDING",
        business_area=program.business_area,
        program=program,
        admin1=admin1,
        identification_key="COLLISION-KEY-002",
        head_of_household=source_individual,
    )
    source_individual.household = source_household
    source_individual.save()

    program.collision_detector = IdentificationKeyCollisionDetector
    program.save()

    detector = IdentificationKeyCollisionDetector(program)
    detector.initialize()
    detector.update_household(source_household)

    already_withdrawn_individual.refresh_from_db()

    assert Individual.all_objects.filter(id=already_withdrawn_individual.id).exists()
    assert already_withdrawn_individual.relationship == REMOVED_BY_COLLISION
    assert "removed_by_collision_detector" in already_withdrawn_individual.internal_data
    collision_data = already_withdrawn_individual.internal_data["removed_by_collision_detector"]
    assert collision_data["previous_relationship"] == original_relationship
    assert "PRIMARY" in collision_data["previous_roles"]
    assert collision_data["was_head_of_household"] is True

    assert already_withdrawn_individual.withdrawn is True
    assert already_withdrawn_individual.withdrawn_date == original_withdrawn_date

    assert not IndividualRoleInHousehold.objects.filter(
        individual=already_withdrawn_individual, household=destination_household
    ).exists()


@pytest.fixture
def merge_destination_individual(destination_household: tuple[Household, Individual]) -> Individual:
    return destination_household[0].individuals(manager="all_objects").get(identification_key="IND-KEY-002")


@pytest.fixture
def other_individual(program: Program) -> Individual:
    return IndividualFactory(
        rdi_merge_status="MERGED",
        business_area=program.business_area,
        program=program,
        identification_key="IND-KEY-OTHER",
    )


@pytest.fixture
def pair_source_other(
    source_household: tuple[Household, Individual], other_individual: Individual, program: Program
) -> BiometricDedupeSimilarityPair:
    return BiometricDeduplicationEngineSimilarityPairFactory(
        program=program,
        individual1=source_household[1],
        individual2=other_individual,
        similarity_score=91,
    )


@pytest.fixture
def pair_source_destination(
    source_household: tuple[Household, Individual], merge_destination_individual: Individual, program: Program
) -> BiometricDedupeSimilarityPair:
    return BiometricDeduplicationEngineSimilarityPairFactory(
        program=program,
        individual1=source_household[1],
        individual2=merge_destination_individual,
    )


@pytest.fixture
def pair_source_only(source_household: tuple[Household, Individual], program: Program) -> BiometricDedupeSimilarityPair:
    return BiometricDeduplicationEngineSimilarityPairFactory(
        program=program,
        individual1=source_household[1],
        individual2=None,
        similarity_score=0,
        status_code=BiometricDedupeSimilarityPair.StatusCode.STATUS_412,
    )


def test_update_individual_moves_biometric_pair_onto_destination(
    source_household: tuple[Household, Individual],
    merge_destination_individual: Individual,
    other_individual: Individual,
    pair_source_other: BiometricDedupeSimilarityPair,
    program: Program,
    django_assert_num_queries,
) -> None:
    detector = IdentificationKeyCollisionDetector(program)

    with django_assert_num_queries(6):
        detector._update_individual(merge_destination_individual, source_household[1])

    # the source pair leaves with the source household cascade in _update_household
    pair = BiometricDedupeSimilarityPair.objects.exclude(pk=pair_source_other.pk).get()
    assert detector.moved_biometric_pair_ids == [pair.pk]
    assert {pair.individual1_id, pair.individual2_id} == {merge_destination_individual.id, other_individual.id}
    assert str(pair.individual1_id) < str(pair.individual2_id)
    assert pair.similarity_score == 91
    assert pair.status_code == BiometricDedupeSimilarityPair.StatusCode.STATUS_200


@pytest.fixture
def pair_destination_other(
    merge_destination_individual: Individual, other_individual: Individual, program: Program
) -> BiometricDedupeSimilarityPair:
    individual1, individual2 = BiometricDedupeSimilarityPair.order_pair(
        merge_destination_individual.id, other_individual.id
    )
    return BiometricDeduplicationEngineSimilarityPairFactory(
        program=program,
        individual1_id=individual1,
        individual2_id=individual2,
        similarity_score=80,
    )


def test_update_individual_keeps_existing_destination_pair_instead_of_moving_source_pair(
    source_household: tuple[Household, Individual],
    merge_destination_individual: Individual,
    pair_source_other: BiometricDedupeSimilarityPair,
    pair_destination_other: BiometricDedupeSimilarityPair,
    program: Program,
) -> None:
    detector = IdentificationKeyCollisionDetector(program)

    detector._update_individual(merge_destination_individual, source_household[1])

    pair = BiometricDedupeSimilarityPair.objects.exclude(pk=pair_source_other.pk).get()
    assert pair.pk == pair_destination_other.pk
    assert pair.similarity_score == 80
    assert detector.moved_biometric_pair_ids == []


def test_update_individual_drops_biometric_pair_between_source_and_destination(
    source_household: tuple[Household, Individual],
    merge_destination_individual: Individual,
    pair_source_destination: BiometricDedupeSimilarityPair,
    program: Program,
) -> None:
    detector = IdentificationKeyCollisionDetector(program)

    detector._update_individual(merge_destination_individual, source_household[1])

    assert not BiometricDedupeSimilarityPair.objects.exclude(pk=pair_source_destination.pk).exists()


def test_update_individual_moves_single_sided_biometric_pair_onto_destination(
    source_household: tuple[Household, Individual],
    merge_destination_individual: Individual,
    pair_source_only: BiometricDedupeSimilarityPair,
    program: Program,
) -> None:
    detector = IdentificationKeyCollisionDetector(program)

    detector._update_individual(merge_destination_individual, source_household[1])

    pair = BiometricDedupeSimilarityPair.objects.exclude(pk=pair_source_only.pk).get()
    assert pair.individual1_id == merge_destination_individual.id
    assert pair.individual2_id is None
    assert pair.status_code == BiometricDedupeSimilarityPair.StatusCode.STATUS_412


@pytest.fixture
def source_household_with_unique_ids(source_household: tuple[Household, Individual]) -> tuple[Household, Individual]:
    household, individual = source_household
    household.originating_id = "API#HH-B"
    household.save(update_fields=["originating_id"])
    individual.originating_id = "API#IND-B"
    individual.country_workspace_id = "CW-16"
    individual.save(update_fields=["originating_id", "country_workspace_id"])
    return source_household


@pytest.fixture
def destination_household_with_unique_ids(
    destination_household: tuple[Household, Individual], merge_destination_individual: Individual
) -> tuple[Household, Individual]:
    household = destination_household[0]
    household.originating_id = "API#HH-A"
    household.save(update_fields=["originating_id"])
    merge_destination_individual.originating_id = "API#IND-A"
    merge_destination_individual.country_workspace_id = "CW-7"
    merge_destination_individual.save(update_fields=["originating_id", "country_workspace_id"])
    return destination_household


def test_update_individual_takes_over_source_unique_ids(
    source_household_with_unique_ids: tuple[Household, Individual],
    destination_household_with_unique_ids: tuple[Household, Individual],
    merge_destination_individual: Individual,
    program: Program,
) -> None:
    detector = IdentificationKeyCollisionDetector(program)

    detector._update_individual(merge_destination_individual, source_household_with_unique_ids[1])

    merge_destination_individual.refresh_from_db()
    assert merge_destination_individual.originating_id == "API#IND-B"
    assert merge_destination_individual.country_workspace_id == "CW-16"
    assert merge_destination_individual.internal_data["collision_replaced_ids"] == [
        {"country_workspace_id": "CW-7", "originating_id": "API#IND-A"}
    ]
    source_individual = Individual.all_objects.get(id=source_household_with_unique_ids[1].id)
    assert source_individual.originating_id is None
    assert source_individual.country_workspace_id is None


def test_update_household_takes_over_source_originating_id(
    source_household_with_unique_ids: tuple[Household, Individual],
    destination_household_with_unique_ids: tuple[Household, Individual],
    program: Program,
) -> None:
    destination_household_obj, head_of_household = destination_household_with_unique_ids
    detector = IdentificationKeyCollisionDetector(program)

    detector._update_household(destination_household_obj, source_household_with_unique_ids[0], head_of_household)

    destination_household_obj.refresh_from_db()
    assert destination_household_obj.originating_id == "API#HH-B"
    assert destination_household_obj.internal_data["collision_replaced_ids"] == [{"originating_id": "API#HH-A"}]
    assert not Household.all_objects.filter(id=source_household_with_unique_ids[0].id).exists()


@pytest.fixture
def destination_household_with_location(
    destination_household_with_unique_ids: tuple[Household, Individual],
) -> tuple[Household, Individual]:
    household = destination_household_with_unique_ids[0]
    household.latitude = 34.5
    household.longitude = 69.2
    household.save(update_fields=["latitude", "longitude"])
    return destination_household_with_unique_ids


@pytest.fixture
def source_household_without_location(source_household: tuple[Household, Individual]) -> Household:
    """Incoming household as the API stores it when the payload carries no admin area and no originating_id."""
    household = source_household[0]
    household.admin1 = None
    household.latitude = None
    household.longitude = None
    household.originating_id = None
    household.save(update_fields=["admin1", "latitude", "longitude", "originating_id"])
    return household


def test_update_household_keeps_destination_values_missing_from_incoming_household(
    source_household_without_location: Household,
    destination_household_with_location: tuple[Household, Individual],
    admin1: Area,
    program: Program,
) -> None:
    household, head_of_household = destination_household_with_location
    detector = IdentificationKeyCollisionDetector(program)

    detector._update_household(household, source_household_without_location, head_of_household)

    household.refresh_from_db()
    assert household.size == 954
    assert household.admin1 == admin1
    assert household.latitude == 34.5
    assert household.longitude == 69.2
    assert household.originating_id == "API#HH-A"
    assert "collision_replaced_ids" not in household.internal_data


@pytest.fixture
def merge_destination_individual_after_earlier_collision(
    destination_household_with_unique_ids: tuple[Household, Individual],
    merge_destination_individual: Individual,
) -> Individual:
    merge_destination_individual.internal_data = {
        "collision_replaced_ids": [{"country_workspace_id": "CW-1", "originating_id": "API#IND-0"}]
    }
    merge_destination_individual.save(update_fields=["internal_data"])
    return merge_destination_individual


def test_update_individual_appends_replaced_ids_on_every_collision(
    source_household_with_unique_ids: tuple[Household, Individual],
    merge_destination_individual_after_earlier_collision: Individual,
    program: Program,
) -> None:
    detector = IdentificationKeyCollisionDetector(program)

    detector._update_individual(
        merge_destination_individual_after_earlier_collision, source_household_with_unique_ids[1]
    )

    merge_destination_individual_after_earlier_collision.refresh_from_db()
    assert merge_destination_individual_after_earlier_collision.internal_data["collision_replaced_ids"] == [
        {"country_workspace_id": "CW-1", "originating_id": "API#IND-0"},
        {"country_workspace_id": "CW-7", "originating_id": "API#IND-A"},
    ]


@pytest.fixture
def merge_destination_individual_without_ids(merge_destination_individual: Individual) -> Individual:
    merge_destination_individual.country_workspace_id = None
    merge_destination_individual.originating_id = None
    merge_destination_individual.save(update_fields=["country_workspace_id", "originating_id"])
    return merge_destination_individual


def test_update_individual_does_not_record_missing_ids(
    source_household_with_unique_ids: tuple[Household, Individual],
    merge_destination_individual_without_ids: Individual,
    program: Program,
) -> None:
    detector = IdentificationKeyCollisionDetector(program)

    detector._update_individual(merge_destination_individual_without_ids, source_household_with_unique_ids[1])

    merge_destination_individual_without_ids.refresh_from_db()
    assert merge_destination_individual_without_ids.country_workspace_id == "CW-16"
    assert "collision_replaced_ids" not in (merge_destination_individual_without_ids.internal_data or {})


@pytest.fixture
def merge_destination_individual_removed_by_collision(merge_destination_individual: Individual) -> Individual:
    merge_destination_individual.internal_data = {
        "removed_by_collision_detector": {"previous_relationship": "SON_DAUGHTER", "withdrawn_by_collision": True}
    }
    merge_destination_individual.relationship = REMOVED_BY_COLLISION
    merge_destination_individual.withdrawn = True
    merge_destination_individual.withdrawn_date = datetime(2025, 1, 1, tzinfo=UTC)
    merge_destination_individual.save(update_fields=["internal_data", "relationship", "withdrawn", "withdrawn_date"])
    return merge_destination_individual


def test_update_individual_restores_member_removed_by_earlier_collision(
    source_household: tuple[Household, Individual],
    merge_destination_individual_removed_by_collision: Individual,
    program: Program,
) -> None:
    detector = IdentificationKeyCollisionDetector(program)

    detector._update_individual(merge_destination_individual_removed_by_collision, source_household[1])

    merge_destination_individual_removed_by_collision.refresh_from_db()
    assert merge_destination_individual_removed_by_collision.withdrawn is False
    assert merge_destination_individual_removed_by_collision.withdrawn_date is None
    assert merge_destination_individual_removed_by_collision.relationship == source_household[1].relationship
    assert "removed_by_collision_detector" not in merge_destination_individual_removed_by_collision.internal_data


def test_process_removed_individual_skips_member_already_removed_by_collision(
    merge_destination_individual_removed_by_collision: Individual,
    program: Program,
    django_assert_num_queries,
) -> None:
    detector = IdentificationKeyCollisionDetector(program)
    marker_before = dict(
        merge_destination_individual_removed_by_collision.internal_data["removed_by_collision_detector"]
    )

    with django_assert_num_queries(0):
        detector._process_removed_individual(
            merge_destination_individual_removed_by_collision,
            str(merge_destination_individual_removed_by_collision.household_id),
            None,
        )

    merge_destination_individual_removed_by_collision.refresh_from_db()
    assert (
        merge_destination_individual_removed_by_collision.internal_data["removed_by_collision_detector"]
        == marker_before
    )


@pytest.fixture
def merge_destination_individual_removed_by_legacy_collision(merge_destination_individual: Individual) -> Individual:
    merge_destination_individual.internal_data = {
        "removed_by_collision_detector": {"previous_relationship": "SON_DAUGHTER"}
    }
    merge_destination_individual.relationship = REMOVED_BY_COLLISION
    merge_destination_individual.withdrawn = True
    merge_destination_individual.withdrawn_date = datetime(2025, 1, 1, tzinfo=UTC)
    merge_destination_individual.save(update_fields=["internal_data", "relationship", "withdrawn", "withdrawn_date"])
    return merge_destination_individual


def test_update_individual_restores_member_removed_by_collision_without_withdrawn_flag(
    source_household: tuple[Household, Individual],
    merge_destination_individual_removed_by_legacy_collision: Individual,
    program: Program,
) -> None:
    detector = IdentificationKeyCollisionDetector(program)

    detector._update_individual(merge_destination_individual_removed_by_legacy_collision, source_household[1])

    merge_destination_individual_removed_by_legacy_collision.refresh_from_db()
    assert merge_destination_individual_removed_by_legacy_collision.withdrawn is False
    assert merge_destination_individual_removed_by_legacy_collision.withdrawn_date is None


@pytest.fixture
def merge_destination_individual_withdrawn_before_collision(merge_destination_individual: Individual) -> Individual:
    merge_destination_individual.internal_data = {
        "removed_by_collision_detector": {"previous_relationship": "SON_DAUGHTER", "withdrawn_by_collision": False}
    }
    merge_destination_individual.withdrawn = True
    merge_destination_individual.withdrawn_date = datetime(2025, 1, 1, tzinfo=UTC)
    merge_destination_individual.save(update_fields=["internal_data", "withdrawn", "withdrawn_date"])
    return merge_destination_individual


def test_update_individual_keeps_withdrawal_made_before_collision(
    source_household: tuple[Household, Individual],
    merge_destination_individual_withdrawn_before_collision: Individual,
    program: Program,
) -> None:
    detector = IdentificationKeyCollisionDetector(program)

    detector._update_individual(merge_destination_individual_withdrawn_before_collision, source_household[1])

    merge_destination_individual_withdrawn_before_collision.refresh_from_db()
    assert merge_destination_individual_withdrawn_before_collision.withdrawn is True
    assert merge_destination_individual_withdrawn_before_collision.withdrawn_date == datetime(2025, 1, 1, tzinfo=UTC)
    assert "removed_by_collision_detector" not in merge_destination_individual_withdrawn_before_collision.internal_data


def test_update_individual_does_not_record_unchanged_ids(
    source_household: tuple[Household, Individual],
    merge_destination_individual: Individual,
    program: Program,
) -> None:
    detector = IdentificationKeyCollisionDetector(program)

    detector._update_individual(merge_destination_individual, source_household[1])

    merge_destination_individual.refresh_from_db()
    assert "collision_replaced_ids" not in (merge_destination_individual.internal_data or {})


DESTINATION_INDIVIDUAL_SYSTEM_VALUES = {
    "first_registration_date": date(2020, 1, 1),
    "age_at_registration": 30,
    "duplicate": True,
    "deduplication_golden_record_status": DUPLICATE,
    "deduplication_golden_record_results": {"duplicates": ["IND-OLD"]},
    "biometric_deduplication_golden_record_status": DUPLICATE,
    "biometric_deduplication_golden_record_results": [{"id": "IND-OLD"}],
    "sanction_list_possible_match": True,
    "sanction_list_confirmed_match": True,
}

DESTINATION_HOUSEHOLD_SYSTEM_VALUES = {
    "first_registration_date": datetime(2020, 1, 1, tzinfo=UTC),
    "total_cash_received": Decimal("500.00"),
    "total_cash_received_usd": Decimal("123.45"),
    "kobo_submission_uuid": UUID("11111111-1111-1111-1111-111111111111"),
}


@pytest.fixture
def merge_destination_individual_with_system_values(merge_destination_individual: Individual) -> Individual:
    Individual.objects.filter(pk=merge_destination_individual.pk).update(**DESTINATION_INDIVIDUAL_SYSTEM_VALUES)
    return merge_destination_individual


@pytest.fixture
def destination_household_with_system_values(
    destination_household: tuple[Household, Individual],
) -> tuple[Household, Individual]:
    Household.objects.filter(pk=destination_household[0].pk).update(**DESTINATION_HOUSEHOLD_SYSTEM_VALUES)
    return destination_household


@pytest.mark.parametrize("field", DESTINATION_INDIVIDUAL_SYSTEM_VALUES)
def test_update_individual_keeps_destination_system_fields(
    field: str,
    source_household: tuple[Household, Individual],
    merge_destination_individual_with_system_values: Individual,
    program: Program,
) -> None:
    detector = IdentificationKeyCollisionDetector(program)

    detector._update_individual(merge_destination_individual_with_system_values, source_household[1])

    merge_destination_individual_with_system_values.refresh_from_db()
    assert (
        getattr(merge_destination_individual_with_system_values, field) == DESTINATION_INDIVIDUAL_SYSTEM_VALUES[field]
    )


@pytest.mark.parametrize("field", DESTINATION_HOUSEHOLD_SYSTEM_VALUES)
def test_update_household_keeps_destination_system_fields(
    field: str,
    source_household: tuple[Household, Individual],
    destination_household_with_system_values: tuple[Household, Individual],
    program: Program,
) -> None:
    destination_household_obj, head_of_household = destination_household_with_system_values
    detector = IdentificationKeyCollisionDetector(program)

    detector._update_household(destination_household_obj, source_household[0], head_of_household)

    destination_household_obj.refresh_from_db()
    assert getattr(destination_household_obj, field) == DESTINATION_HOUSEHOLD_SYSTEM_VALUES[field]


@pytest.fixture
def member_withdrawn_by_collision_with_invalidated_passport(program: Program, poland: Country) -> Individual:
    """Population HH-RETURN: head Bob and Anna, withdrawn by an earlier collision that invalidated her passport."""
    head = IndividualFactory(
        rdi_merge_status="MERGED",
        business_area=program.business_area,
        program=program,
        identification_key="IND-RETURN-B",
        relationship="HEAD",
        household=None,
    )
    household = HouseholdFactory(
        rdi_merge_status="MERGED",
        business_area=program.business_area,
        program=program,
        identification_key="HH-RETURN",
        head_of_household=head,
        create_role=False,
    )
    head.household = household
    head.save(update_fields=["household"])
    member = IndividualFactory(
        rdi_merge_status="MERGED",
        business_area=program.business_area,
        program=program,
        identification_key="IND-RETURN-A",
        relationship=REMOVED_BY_COLLISION,
        household=household,
        withdrawn=True,
        withdrawn_date=datetime(2025, 1, 1, tzinfo=UTC),
        internal_data={
            "removed_by_collision_detector": {"previous_relationship": "WIFE_HUSBAND", "withdrawn_by_collision": True}
        },
    )
    DocumentFactory(
        individual=member,
        document_number="P-123",
        type=DocumentTypeFactory(key="passport"),
        country=poland,
        status=Document.STATUS_INVALID,
    )
    return member


@pytest.fixture
def household_bringing_withdrawn_member_back(program: Program, poland: Country) -> Household:
    """Incoming HH-RETURN with Bob and Anna again, Anna bringing the same passport P-123."""
    head = PendingIndividualFactory(
        business_area=program.business_area,
        program=program,
        identification_key="IND-RETURN-B",
        relationship="HEAD",
        household=None,
    )
    household = PendingHouseholdFactory(
        business_area=program.business_area,
        program=program,
        identification_key="HH-RETURN",
        head_of_household=head,
        create_role=False,
    )
    head.household = household
    head.save(update_fields=["household"])
    member = PendingIndividualFactory(
        business_area=program.business_area,
        program=program,
        identification_key="IND-RETURN-A",
        relationship="WIFE_HUSBAND",
        household=household,
    )
    PendingDocumentFactory(
        individual=member,
        document_number="P-123",
        type=DocumentTypeFactory(key="passport"),
        country=poland,
        status=Document.STATUS_PENDING,
    )
    return household


def test_update_household_sends_documents_of_member_returning_after_collision_to_investigation(
    member_withdrawn_by_collision_with_invalidated_passport: Individual,
    household_bringing_withdrawn_member_back: Household,
    program: Program,
) -> None:
    """The withdrawal invalidated the passport; unwithdraw() would move it to NEED_INVESTIGATION, so must the return."""
    detector = IdentificationKeyCollisionDetector(program)

    detector.update_household(household_bringing_withdrawn_member_back)

    member = member_withdrawn_by_collision_with_invalidated_passport
    member.refresh_from_db()
    assert member.withdrawn is False
    assert list(member.documents(manager="all_objects").values_list("document_number", "status")) == [
        ("P-123", Document.STATUS_NEED_INVESTIGATION)
    ]


@pytest.fixture
def household_bringing_withdrawn_member_back_with_new_id_card(program: Program, poland: Country) -> Household:
    """Incoming HH-RETURN with Bob and Anna again, Anna bringing passport P-123 and a new ID card ID-456."""
    head = PendingIndividualFactory(
        business_area=program.business_area,
        program=program,
        identification_key="IND-RETURN-B",
        relationship="HEAD",
        household=None,
    )
    household = PendingHouseholdFactory(
        business_area=program.business_area,
        program=program,
        identification_key="HH-RETURN",
        head_of_household=head,
        create_role=False,
    )
    head.household = household
    head.save(update_fields=["household"])
    member = PendingIndividualFactory(
        business_area=program.business_area,
        program=program,
        identification_key="IND-RETURN-A",
        relationship="WIFE_HUSBAND",
        household=household,
    )
    PendingDocumentFactory(
        individual=member,
        document_number="P-123",
        type=DocumentTypeFactory(key="passport"),
        country=poland,
        status=Document.STATUS_PENDING,
    )
    PendingDocumentFactory(
        individual=member,
        document_number="ID-456",
        type=DocumentTypeFactory(key="national_id"),
        country=poland,
        status=Document.STATUS_PENDING,
    )
    return household


def test_update_household_keeps_new_document_of_returning_member_pending_for_deduplication(
    member_withdrawn_by_collision_with_invalidated_passport: Individual,
    household_bringing_withdrawn_member_back_with_new_id_card: Household,
    program: Program,
) -> None:
    """Only the passport the withdrawal invalidated goes to NEED_INVESTIGATION; the new ID card stays PENDING."""
    detector = IdentificationKeyCollisionDetector(program)

    detector.update_household(household_bringing_withdrawn_member_back_with_new_id_card)

    member = member_withdrawn_by_collision_with_invalidated_passport
    assert set(member.documents(manager="all_objects").values_list("document_number", "status")) == {
        ("P-123", Document.STATUS_NEED_INVESTIGATION),
        ("ID-456", Document.STATUS_PENDING),
    }


def test_find_individual_collisions_maps_incoming_member_to_population_member_without_merging(
    source_household: tuple[Household, Individual],
    destination_household: tuple[Household, Individual],
    merge_destination_individual: Individual,
    program: Program,
) -> None:
    detector = IdentificationKeyCollisionDetector(program)

    collisions = detector.find_incoming_individual_collisions_with_population_individuals(
        Household.all_objects.filter(pk=source_household[0].pk)
    )

    assert collisions == {source_household[1].id: merge_destination_individual.id}
    merge_destination_individual.refresh_from_db()
    assert merge_destination_individual.phone_no == "+48123123123"


@pytest.fixture
def incoming_member_new_to_household(source_household: tuple[Household, Individual], program: Program) -> Individual:
    return PendingIndividualFactory(
        business_area=program.business_area,
        program=program,
        identification_key="IND-KEY-NEW",
        household=source_household[0],
    )


def test_find_individual_collisions_leaves_out_incoming_member_new_to_household(
    source_household: tuple[Household, Individual],
    destination_household: tuple[Household, Individual],
    merge_destination_individual: Individual,
    incoming_member_new_to_household: Individual,
    program: Program,
) -> None:
    detector = IdentificationKeyCollisionDetector(program)

    collisions = detector.find_incoming_individual_collisions_with_population_individuals(
        Household.all_objects.filter(pk=source_household[0].pk)
    )

    assert collisions == {source_household[1].id: merge_destination_individual.id}


@pytest.fixture
def members_with_blank_key_in_both_households(
    source_household: tuple[Household, Individual],
    destination_household: tuple[Household, Individual],
    program: Program,
) -> None:
    PendingIndividualFactory(
        business_area=program.business_area,
        program=program,
        identification_key="",
        household=source_household[0],
    )
    IndividualFactory(
        business_area=program.business_area,
        program=program,
        identification_key="",
        household=destination_household[0],
    )


def test_find_individual_collisions_does_not_match_members_by_blank_key(
    source_household: tuple[Household, Individual],
    merge_destination_individual: Individual,
    members_with_blank_key_in_both_households: None,
    program: Program,
) -> None:
    detector = IdentificationKeyCollisionDetector(program)

    collisions = detector.find_incoming_individual_collisions_with_population_individuals(
        Household.all_objects.filter(pk=source_household[0].pk)
    )

    assert collisions == {source_household[1].id: merge_destination_individual.id}


def test_find_individual_collisions_returns_nothing_for_household_without_collision(
    source_household: tuple[Household, Individual],
    program: Program,
) -> None:
    detector = IdentificationKeyCollisionDetector(program)

    assert (
        detector.find_incoming_individual_collisions_with_population_individuals(
            Household.all_objects.filter(pk=source_household[0].pk)
        )
        == {}
    )


@pytest.fixture
def incoming_household_without_key(source_household: tuple[Household, Individual]) -> Household:
    household, _ = source_household
    household.identification_key = None
    household.save(update_fields=["identification_key"])
    return household


def test_find_individual_collisions_returns_nothing_for_household_without_key(
    incoming_household_without_key: Household,
    destination_household: tuple[Household, Individual],
    program: Program,
) -> None:
    detector = IdentificationKeyCollisionDetector(program)

    collisions = detector.find_incoming_individual_collisions_with_population_individuals(
        Household.all_objects.filter(pk=incoming_household_without_key.pk)
    )

    assert collisions == {}


def test_noop_detector_detects_no_individual_collisions(
    source_household: tuple[Household, Individual],
    destination_household: tuple[Household, Individual],
    program: Program,
) -> None:
    detector = NoopCollisionDetector(program)

    assert (
        detector.find_incoming_individual_collisions_with_population_individuals(
            Household.all_objects.filter(pk=source_household[0].pk)
        )
        == {}
    )


def test_get_update_data_leaves_out_many_to_many_fields(
    source_household: tuple[Household, Individual],
    program: Program,
) -> None:
    """QuerySet.update() cannot write many-to-many fields, so they must not reach the copied data."""
    detector = IdentificationKeyCollisionDetector(program)

    data = detector._get_update_data(source_household[0], exclude=set())

    assert {"extra_rdis", "representatives"} & data.keys() == set()


def test_abstract_detector_requires_subclass_to_find_individual_collisions(
    source_household: tuple[Household, Individual],
    program: Program,
) -> None:
    detector = AbstractCollisionDetector(program)

    with pytest.raises(NotImplementedError):
        detector.find_incoming_individual_collisions_with_population_individuals(
            Household.all_objects.filter(pk=source_household[0].pk)
        )


@pytest.fixture
def weight_pdu_field(program: Program) -> FlexibleAttribute:
    return FlexibleAttributeForPDUFactory(label="Weight", program=program)


@pytest.fixture
def merge_destination_individual_with_collected_pdu_round(
    merge_destination_individual: Individual, weight_pdu_field: FlexibleAttribute
) -> Individual:
    merge_destination_individual.flex_fields = {
        "muac": 10,
        weight_pdu_field.name: {"1": {"value": "70", "collection_date": "2026-01-15"}},
    }
    merge_destination_individual.save(update_fields=["flex_fields"])
    return merge_destination_individual


@pytest.fixture
def source_individual_with_pdu_placeholder(
    source_household: tuple[Household, Individual], weight_pdu_field: FlexibleAttribute
) -> Individual:
    individual = source_household[1]
    individual.flex_fields = {"muac": 0, weight_pdu_field.name: {"1": {"value": None}}}
    individual.save(update_fields=["flex_fields"])
    return individual


def test_update_individual_keeps_collected_pdu_rounds_and_replaces_other_flex_fields(
    merge_destination_individual_with_collected_pdu_round: Individual,
    source_individual_with_pdu_placeholder: Individual,
    weight_pdu_field: FlexibleAttribute,
    program: Program,
) -> None:
    detector = IdentificationKeyCollisionDetector(program)

    detector._update_individual(
        merge_destination_individual_with_collected_pdu_round, source_individual_with_pdu_placeholder
    )

    merge_destination_individual_with_collected_pdu_round.refresh_from_db()
    assert merge_destination_individual_with_collected_pdu_round.flex_fields == {
        "muac": 0,
        weight_pdu_field.name: {"1": {"value": "70", "collection_date": "2026-01-15"}},
    }


@pytest.fixture
def source_individual_with_xlsx_pdu_round_1(
    source_household: tuple[Household, Individual], weight_pdu_field: FlexibleAttribute
) -> Individual:
    individual = source_household[1]
    individual.flex_fields = {
        "muac": 0,
        weight_pdu_field.name: {
            "1": {"value": "65", "collection_date": "2026-02-01"},
            "2": {"value": None},
        },
    }
    individual.save(update_fields=["flex_fields"])
    return individual


@pytest.mark.parametrize(
    ("destination_rounds", "expected_rounds"),
    [
        (
            {"1": {"value": None}, "2": {"value": None}},
            {"1": {"value": "65", "collection_date": "2026-02-01"}, "2": {"value": None}},
        ),
        (
            {"1": {"value": "70", "collection_date": "2026-01-15"}, "2": {"value": None}},
            {"1": {"value": "65", "collection_date": "2026-02-01"}, "2": {"value": None}},
        ),
        (
            {"1": {"value": None}, "2": {"value": "72", "collection_date": "2026-03-01"}},
            {
                "1": {"value": "65", "collection_date": "2026-02-01"},
                "2": {"value": "72", "collection_date": "2026-03-01"},
            },
        ),
    ],
    ids=["destination_round_empty", "destination_round_collected", "destination_other_round_collected"],
)
def test_update_individual_takes_incoming_pdu_round_value_and_keeps_other_collected_rounds(
    destination_rounds: dict,
    expected_rounds: dict,
    merge_destination_individual: Individual,
    source_individual_with_xlsx_pdu_round_1: Individual,
    weight_pdu_field: FlexibleAttribute,
    program: Program,
) -> None:
    merge_destination_individual.flex_fields = {"muac": 10, weight_pdu_field.name: destination_rounds}
    merge_destination_individual.save(update_fields=["flex_fields"])
    detector = IdentificationKeyCollisionDetector(program)

    detector._update_individual(merge_destination_individual, source_individual_with_xlsx_pdu_round_1)

    merge_destination_individual.refresh_from_db()
    assert merge_destination_individual.flex_fields == {"muac": 0, weight_pdu_field.name: expected_rounds}


@pytest.fixture
def anna_in_population(program: Program) -> Individual:
    household = HouseholdFactory(
        business_area=program.business_area,
        program=program,
        identification_key="HH-1",
        head_of_household__identification_key="IND-ANNA",
        create_role=False,
    )
    return household.head_of_household


@pytest.fixture
def household_of_maria(program: Program) -> Household:
    return HouseholdFactory(
        business_area=program.business_area,
        program=program,
        identification_key="HH-2",
        head_of_household__identification_key="IND-MARIA",
        create_role=False,
    )


@pytest.fixture
def incoming_households_sharing_collector(program: Program) -> tuple[Household, Household]:
    """Incoming HH-1 with Anna and HH-2 with Maria; Anna is the primary collector for HH-2."""
    household_of_anna = PendingHouseholdFactory(
        business_area=program.business_area,
        program=program,
        identification_key="HH-1",
        head_of_household__identification_key="IND-ANNA",
        create_role=False,
    )
    household_of_maria = PendingHouseholdFactory(
        business_area=program.business_area,
        program=program,
        identification_key="HH-2",
        head_of_household__identification_key="IND-MARIA",
        create_role=False,
    )
    IndividualRoleInHouseholdFactory(
        household=household_of_maria,
        individual=household_of_anna.head_of_household,
        role=ROLE_PRIMARY,
        rdi_merge_status="PENDING",
    )
    return household_of_anna, household_of_maria


@pytest.mark.parametrize(
    ("first", "second"),
    [(0, 1), (1, 0)],
    ids=["household_of_collector_first", "household_with_outside_collector_first"],
)
def test_update_household_keeps_collector_who_is_member_of_another_colliding_household(
    first: int,
    second: int,
    incoming_households_sharing_collector: tuple[Household, Household],
    anna_in_population: Individual,
    household_of_maria: Household,
    program: Program,
) -> None:
    detector = IdentificationKeyCollisionDetector(program)

    detector.update_household(incoming_households_sharing_collector[first])
    detector.update_household(incoming_households_sharing_collector[second])

    roles = IndividualRoleInHousehold.all_objects.filter(household=household_of_maria)
    assert list(roles.values_list("individual_id", "role", "rdi_merge_status")) == [
        (anna_in_population.id, ROLE_PRIMARY, "MERGED")
    ]
