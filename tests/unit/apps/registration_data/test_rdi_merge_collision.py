from collections.abc import Iterator
import datetime as dt
from unittest.mock import patch

from constance.test import override_config
import pytest

from extras.test_utils.factories import (
    AreaFactory,
    AreaTypeFactory,
    BiometricDeduplicationEngineSimilarityPairFactory,
    BusinessAreaFactory,
    CountryFactory,
    DocumentTypeFactory,
    HouseholdFactory,
    IndividualFactory,
    IndividualRoleInHouseholdFactory,
    PendingDocumentFactory,
    PendingHouseholdFactory,
    PendingIndividualFactory,
    ProgramFactory,
    RegistrationDataImportFactory,
)
from hope.apps.grievance.models import GrievanceTicket
from hope.apps.household.const import HOST, MALE, REFUGEE, REMOVED_BY_COLLISION, ROLE_PRIMARY
from hope.apps.household.documents import get_household_doc, get_individual_doc
from hope.apps.household.services.index_management import rebuild_program_indexes
from hope.apps.household.signals import individual_deleted, individual_withdrawn
from hope.apps.program.collision_detectors import IdentificationKeyCollisionDetector
from hope.apps.registration_data.services.deduplication_engine import DeduplicationEngineService
from hope.apps.registration_data.tasks.rdi_merge import RdiMergeTask
from hope.models import (
    BiometricDedupeSimilarityPair,
    BusinessArea,
    Document,
    Household,
    Individual,
    IndividualRoleInHousehold,
    Program,
    RegistrationDataImport,
)
from hope.models.utils import MergeStatusModel

pytestmark = [
    pytest.mark.usefixtures("django_elasticsearch_setup"),
    pytest.mark.elasticsearch,
    pytest.mark.django_db,
    pytest.mark.xdist_group(name="elasticsearch"),
]


@pytest.fixture
def poland() -> object:
    return CountryFactory(name="Poland", iso_code2="PL", iso_code3="POL", iso_num="616")


@pytest.fixture
def germany() -> object:
    return CountryFactory(name="Germany", iso_code2="DE", iso_code3="DEU", iso_num="276")


@pytest.fixture
def business_area(poland: object, germany: object) -> object:
    business_area = BusinessAreaFactory(slug="afghanistan", name="Afghanistan")
    business_area.countries.add(poland, germany)
    return business_area


@pytest.fixture
def program(business_area: object) -> Program:
    return ProgramFactory(
        name="Test Program for Household",
        status=Program.ACTIVE,
        business_area=business_area,
    )


@pytest.fixture
def state(poland: object) -> object:
    return AreaTypeFactory(name="State", area_level=1, country=poland)


@pytest.fixture
def admin1(state: object) -> object:
    return AreaFactory(name="Kabul", area_type=state, p_code="AF11")


@pytest.fixture
def merged_rdi(program: Program) -> RegistrationDataImport:
    return RegistrationDataImportFactory(program=program, status=RegistrationDataImport.MERGED)


@pytest.fixture
def in_review_rdi(program: Program) -> RegistrationDataImport:
    return RegistrationDataImportFactory(program=program, status=RegistrationDataImport.IN_REVIEW)


@pytest.fixture
def pending_household(
    program: Program, admin1: object, in_review_rdi: RegistrationDataImport
) -> tuple[Household, Individual]:
    pending_individual = PendingIndividualFactory(
        unicef_id="IND-00-0000.0011",
        rdi_merge_status=MergeStatusModel.PENDING,
        business_area=program.business_area,
        program=program,
        sex=MALE,
        phone_no="+48555444333",
        identification_key="IND-KEY-002",
        registration_data_import=in_review_rdi,
        household=None,
        birth_date=dt.date(2000, 1, 1),
    )
    household = PendingHouseholdFactory(
        unicef_id="HH-20-0000.0002",
        rdi_merge_status=MergeStatusModel.PENDING,
        business_area=program.business_area,
        program=program,
        admin1=admin1,
        size=954,
        returnee=True,
        identification_key="SAME-KEY-001",
        registration_data_import=in_review_rdi,
        head_of_household=pending_individual,
        create_role=False,
    )

    pending_individual.flex_fields = {"muac": 0}
    pending_individual.household = household
    pending_individual.save(update_fields=["flex_fields", "household"])
    household.flex_fields = {"eggs": "SOURCE"}
    household.save(update_fields=["flex_fields"])

    return (household, pending_individual)


@pytest.fixture
def merged_household(
    program: Program, admin1: object, merged_rdi: RegistrationDataImport
) -> tuple[Household, tuple[Individual, Individual]]:
    ind1 = IndividualFactory(
        unicef_id="IND-00-0000.2001",
        rdi_merge_status=MergeStatusModel.MERGED,
        business_area=program.business_area,
        program=program,
        sex=MALE,
        phone_no="+48111222333",
        full_name="Destination Individual",
        given_name="Destination",
        family_name="Individual",
        identification_key="IND-KEY-001",
        registration_data_import=merged_rdi,
        household=None,
        birth_date=dt.date(1990, 1, 1),
    )
    ind2 = IndividualFactory(
        unicef_id="IND-00-0000.00134",
        rdi_merge_status=MergeStatusModel.MERGED,
        business_area=program.business_area,
        program=program,
        sex=MALE,
        phone_no="+48123123123",
        identification_key="IND-KEY-002",
        registration_data_import=merged_rdi,
        household=None,
        birth_date=dt.date(1995, 1, 1),
    )
    household = HouseholdFactory(
        unicef_id="HH-20-0000.2002",
        rdi_merge_status=MergeStatusModel.MERGED,
        business_area=program.business_area,
        program=program,
        admin1=admin1,
        size=3,
        returnee=False,
        address="Destination Address",
        identification_key="SAME-KEY-001",
        registration_data_import=merged_rdi,
        head_of_household=ind1,
        create_role=False,
    )
    ind2.household = household
    ind2.save(update_fields=["household"])

    ind1.flex_fields = {"muac": 10}
    ind1.save(update_fields=["flex_fields"])
    household.flex_fields = {"eggs": "DESTINATION"}
    household.save(update_fields=["flex_fields"])

    return (household, (ind1, ind2))


@pytest.fixture
def pending_household_one(program: Program, in_review_rdi: RegistrationDataImport) -> Household:
    individual = PendingIndividualFactory(
        rdi_merge_status=MergeStatusModel.PENDING,
        business_area=program.business_area,
        program=program,
        sex=MALE,
        identification_key="MULTI-IND-KEY-001",
        registration_data_import=in_review_rdi,
        household=None,
        birth_date=dt.date(2000, 1, 1),
    )
    household = PendingHouseholdFactory(
        rdi_merge_status=MergeStatusModel.PENDING,
        business_area=program.business_area,
        program=program,
        size=11,
        identification_key="MULTI-HH-KEY-001",
        registration_data_import=in_review_rdi,
        head_of_household=individual,
        create_role=False,
    )
    individual.household = household
    individual.save(update_fields=["household"])
    return household


@pytest.fixture
def pending_household_two(program: Program, in_review_rdi: RegistrationDataImport) -> Household:
    individual = PendingIndividualFactory(
        rdi_merge_status=MergeStatusModel.PENDING,
        business_area=program.business_area,
        program=program,
        sex=MALE,
        identification_key="MULTI-IND-KEY-002",
        registration_data_import=in_review_rdi,
        household=None,
        birth_date=dt.date(2000, 1, 1),
    )
    household = PendingHouseholdFactory(
        rdi_merge_status=MergeStatusModel.PENDING,
        business_area=program.business_area,
        program=program,
        size=12,
        identification_key="MULTI-HH-KEY-002",
        registration_data_import=in_review_rdi,
        head_of_household=individual,
        create_role=False,
    )
    individual.household = household
    individual.save(update_fields=["household"])
    return household


@pytest.fixture
def pending_household_three(program: Program, in_review_rdi: RegistrationDataImport) -> Household:
    individual = PendingIndividualFactory(
        rdi_merge_status=MergeStatusModel.PENDING,
        business_area=program.business_area,
        program=program,
        sex=MALE,
        identification_key="MULTI-IND-KEY-003",
        registration_data_import=in_review_rdi,
        household=None,
        birth_date=dt.date(2000, 1, 1),
    )
    household = PendingHouseholdFactory(
        rdi_merge_status=MergeStatusModel.PENDING,
        business_area=program.business_area,
        program=program,
        size=13,
        identification_key="MULTI-HH-KEY-003",
        registration_data_import=in_review_rdi,
        head_of_household=individual,
        create_role=False,
    )
    individual.household = household
    individual.save(update_fields=["household"])
    return household


@pytest.fixture
def merged_target_one(program: Program, merged_rdi: RegistrationDataImport) -> Household:
    individual = IndividualFactory(
        rdi_merge_status=MergeStatusModel.MERGED,
        business_area=program.business_area,
        program=program,
        sex=MALE,
        identification_key="MULTI-IND-KEY-001",
        registration_data_import=merged_rdi,
        household=None,
        birth_date=dt.date(1990, 1, 1),
    )
    return HouseholdFactory(
        rdi_merge_status=MergeStatusModel.MERGED,
        business_area=program.business_area,
        program=program,
        size=1,
        identification_key="MULTI-HH-KEY-001",
        registration_data_import=merged_rdi,
        head_of_household=individual,
        create_role=False,
    )


@pytest.fixture
def merged_target_two(program: Program, merged_rdi: RegistrationDataImport) -> Household:
    individual = IndividualFactory(
        rdi_merge_status=MergeStatusModel.MERGED,
        business_area=program.business_area,
        program=program,
        sex=MALE,
        identification_key="MULTI-IND-KEY-002",
        registration_data_import=merged_rdi,
        household=None,
        birth_date=dt.date(1990, 1, 1),
    )
    return HouseholdFactory(
        rdi_merge_status=MergeStatusModel.MERGED,
        business_area=program.business_area,
        program=program,
        size=1,
        identification_key="MULTI-HH-KEY-002",
        registration_data_import=merged_rdi,
        head_of_household=individual,
        create_role=False,
    )


def test_process_collisions_multiple_households(
    program: Program,
    pending_household_one: Household,
    pending_household_two: Household,
    pending_household_three: Household,
    merged_target_one: Household,
    merged_target_two: Household,
    in_review_rdi: RegistrationDataImport,
) -> None:
    """Two of three pending households collide, each with a different merged target.

    1. Colliding households are excluded from the merge list; the rest stay in it
    2. Each merged target is updated with its colliding household's data and deleted sources
    3. Every collided target gets the in-review RDI in extra_rdis
    """
    from hope.apps.program.collision_detectors import IdentificationKeyCollisionDetector
    from hope.apps.registration_data.tasks.rdi_merge import RdiMergeTask

    program.collision_detector = IdentificationKeyCollisionDetector
    program.save(update_fields=["collision_detector"])
    household_ids = [pending_household_one.id, pending_household_two.id, pending_household_three.id]

    households_to_merge_ids, household_ids_to_exclude, collided_ids = RdiMergeTask()._detect_collisions(
        in_review_rdi, household_ids
    )
    RdiMergeTask()._process_collisions(in_review_rdi, household_ids_to_exclude, collided_ids)

    assert households_to_merge_ids == [pending_household_three.id]
    assert set(household_ids_to_exclude) == {pending_household_one.id, pending_household_two.id}
    assert set(collided_ids) == {str(merged_target_one.id), str(merged_target_two.id)}

    assert not Household.all_objects.filter(id=pending_household_one.id).exists()
    assert not Household.all_objects.filter(id=pending_household_two.id).exists()
    assert Household.all_objects.filter(id=pending_household_three.id).exists()

    merged_target_one.refresh_from_db()
    merged_target_two.refresh_from_db()
    assert merged_target_one.size == 11
    assert merged_target_two.size == 12

    assert in_review_rdi in merged_target_one.extra_rdis.all()
    assert in_review_rdi in merged_target_two.extra_rdis.all()


def test_detect_collisions_query_count(
    program: Program,
    pending_household_one: Household,
    pending_household_two: Household,
    pending_household_three: Household,
    in_review_rdi: RegistrationDataImport,
    django_assert_num_queries: object,
) -> None:
    """Collision detection issues a constant number of queries regardless of household count.

    One query fetches the chunk of pending households, one loads the program's
    identification keys. A detector reading household fields outside .only("id",
    "identification_key") would add one deferred-field query per household and
    break this count.
    """
    from hope.apps.program.collision_detectors import IdentificationKeyCollisionDetector
    from hope.apps.registration_data.tasks.rdi_merge import RdiMergeTask

    program.collision_detector = IdentificationKeyCollisionDetector
    program.save(update_fields=["collision_detector"])
    household_ids = [pending_household_one.id, pending_household_two.id, pending_household_three.id]

    with django_assert_num_queries(2):
        households_to_merge_ids, household_ids_to_exclude, collided_ids = RdiMergeTask()._detect_collisions(
            in_review_rdi, household_ids
        )

    assert set(households_to_merge_ids) == set(household_ids)
    assert household_ids_to_exclude == []
    assert collided_ids == []


def test_merge_rdi_with_collision(
    program: Program,
    pending_household: tuple[Household, Individual],
    merged_household: tuple[Household, tuple[Individual, Individual]],
    in_review_rdi: RegistrationDataImport,
) -> None:
    """
    1. Create RdiMergeTask
    2. Pending Household which is collided should be removed
    3. Pending Individual which is collided should be removed
    4. Merged household should be updated with the pending household data
    5. Merged individual should be updated with the pending individual data
    5. Merged household should have added in_review_rdi to extra_rdis m2m
    """
    from hope.apps.program.collision_detectors import IdentificationKeyCollisionDetector
    from hope.apps.registration_data.tasks.rdi_merge import RdiMergeTask

    program.collision_detector = IdentificationKeyCollisionDetector
    program.save(update_fields=["collision_detector"])

    pending_household_obj, pending_individual = pending_household
    merged_household_obj, (merged_individual_to_remove, merged_individual) = merged_household

    pending_household_id = pending_household_obj.id
    pending_individual_id = pending_individual.id
    original_merged_size = merged_household_obj.size
    original_merged_flex_fields = merged_household_obj.flex_fields.copy()

    assert pending_household_obj.identification_key == merged_household_obj.identification_key

    task = RdiMergeTask()
    task.execute(str(in_review_rdi.id))

    in_review_rdi.refresh_from_db()
    merged_household_obj.refresh_from_db()
    merged_individual.refresh_from_db()

    assert in_review_rdi.status == RegistrationDataImport.MERGED

    assert not Household.all_objects.filter(id=pending_household_id).exists()
    assert not Individual.all_objects.filter(id=pending_individual_id).exists()

    assert merged_household_obj.size == pending_household_obj.size
    assert merged_household_obj.returnee == pending_household_obj.returnee
    assert merged_household_obj.flex_fields.get("eggs") == pending_household_obj.flex_fields.get("eggs")
    assert merged_household_obj.size != original_merged_size
    assert merged_household_obj.flex_fields.get("eggs") != original_merged_flex_fields.get("eggs")

    individual_to_check = merged_household_obj.individuals.get(identification_key=pending_individual.identification_key)
    assert individual_to_check.flex_fields.get("muac") == pending_individual.flex_fields.get("muac")

    merged_individual_to_remove.refresh_from_db()
    assert Individual.all_objects.filter(id=merged_individual_to_remove.id).exists()
    assert merged_individual_to_remove.withdrawn is True
    assert merged_individual_to_remove.relationship == REMOVED_BY_COLLISION
    assert "removed_by_collision_detector" in merged_individual_to_remove.internal_data

    assert in_review_rdi in merged_household_obj.extra_rdis.all()


@pytest.fixture
def household_collected_by_colliding_member(
    pending_household: tuple[Household, Individual], pending_household_three: Household
) -> Household:
    """Household new to the population, whose collector is a member of the colliding household."""
    IndividualRoleInHouseholdFactory(
        household=pending_household_three,
        individual=pending_household[1],
        role=ROLE_PRIMARY,
        rdi_merge_status=MergeStatusModel.PENDING,
    )
    return pending_household_three


def test_merge_rdi_with_collision_keeps_collided_member_as_collector_of_another_household(
    merged_household: tuple[Household, tuple[Individual, Individual]],
    household_collected_by_colliding_member: Household,
    in_review_rdi: RegistrationDataImport,
    indexed_collision: object,
) -> None:
    _, (_, merged_individual) = merged_household

    RdiMergeTask().execute(str(in_review_rdi.id))

    roles = IndividualRoleInHousehold.all_objects.filter(household_id=household_collected_by_colliding_member.id)
    assert list(roles.values_list("individual_id", "role", "rdi_merge_status")) == [
        (merged_individual.id, ROLE_PRIMARY, MergeStatusModel.MERGED)
    ]


@pytest.fixture
def new_passport_on_incoming_member(
    program: Program, poland: object, pending_household: tuple[Household, Individual]
) -> Document:
    return PendingDocumentFactory(
        individual=pending_household[1],
        program=program,
        type=DocumentTypeFactory(key="passport", is_identity_document=True),
        country=poland,
        document_number="NEW-PASSPORT-1",
        status=Document.STATUS_PENDING,
    )


def test_merge_rdi_with_collision_deduplicates_document_moved_onto_collided_member(
    program: Program,
    merged_household: tuple[Household, tuple[Individual, Individual]],
    in_review_rdi: RegistrationDataImport,
    new_passport_on_incoming_member: Document,
) -> None:
    program.collision_detector = IdentificationKeyCollisionDetector
    program.save(update_fields=["collision_detector"])

    RdiMergeTask().execute(str(in_review_rdi.id))

    document = Document.objects.get(pk=new_passport_on_incoming_member.pk)
    assert document.individual == merged_household[1][1]
    assert document.status == Document.STATUS_VALID


@pytest.fixture
def individual_deleted_calls() -> Iterator[list]:
    calls = []

    def receiver(sender: object, instance: Individual, **kwargs: object) -> None:
        calls.append(instance)

    individual_deleted.connect(receiver, weak=False)
    yield calls
    individual_deleted.disconnect(receiver)


@pytest.fixture
def individual_withdrawn_calls() -> Iterator[list]:
    calls = []

    def receiver(sender: object, instance: Individual, **kwargs: object) -> None:
        calls.append(instance)

    individual_withdrawn.connect(receiver, weak=False)
    yield calls
    individual_withdrawn.disconnect(receiver)


def test_merge_rdi_with_collision_does_not_send_individual_deleted_signal(
    program: Program,
    pending_household: tuple[Household, Individual],
    merged_household: tuple[Household, tuple[Individual, Individual]],
    in_review_rdi: RegistrationDataImport,
    individual_deleted_calls: list,
) -> None:
    """Dropping the pending source rows must not send individual_deleted per member (adjust_program_size job each)."""
    program.collision_detector = IdentificationKeyCollisionDetector
    program.save(update_fields=["collision_detector"])

    RdiMergeTask().execute(str(in_review_rdi.id))

    assert individual_deleted_calls == []


def test_merge_rdi_with_collision_does_not_send_individual_withdrawn_signal(
    program: Program,
    pending_household: tuple[Household, Individual],
    merged_household: tuple[Household, tuple[Individual, Individual]],
    in_review_rdi: RegistrationDataImport,
    individual_withdrawn_calls: list,
) -> None:
    """Collision processing must not send individual_withdrawn signal per withdrawn individual.

    The rdi_merged signal at the end already triggers adjust_program_size once.
    Sending individual_withdrawn during collisions would spam N redundant tasks.
    """
    program.collision_detector = IdentificationKeyCollisionDetector
    program.save(update_fields=["collision_detector"])

    RdiMergeTask().execute(str(in_review_rdi.id))

    assert individual_withdrawn_calls == []


def test_merge_schedules_recalculation_for_collided_households(
    program: Program,
    pending_household: tuple[Household, Individual],
    merged_household: tuple[Household, tuple[Individual, Individual]],
    in_review_rdi: RegistrationDataImport,
    django_capture_on_commit_callbacks,
) -> None:
    """A collision merge withdraws members of the existing household, so its counters have to change."""
    program.collision_detector = IdentificationKeyCollisionDetector
    program.save(update_fields=["collision_detector"])
    merged_household_obj, _ = merged_household

    with patch(
        "hope.apps.registration_data.tasks.rdi_merge.recalculate_population_fields_async_task"
    ) as mock_recalculate:
        with django_capture_on_commit_callbacks(execute=True):
            RdiMergeTask().execute(str(in_review_rdi.id))

    scheduled_ids = mock_recalculate.call_args.args[0]
    assert str(merged_household_obj.id) in scheduled_ids


@patch("hope.apps.registration_data.services.deduplication_engine.DeduplicationEngineAPI")
def test_merge_rdi_with_collision_creates_biometric_ticket_for_pair_moved_to_destination(
    deduplication_engine_api_mock: object,
    program: Program,
    merged_rdi: RegistrationDataImport,
    in_review_rdi: RegistrationDataImport,
) -> None:
    """A biometric pair found for the incoming member still gets adjudicated after the collision merge."""
    # 1. Program: CW-ingesting business area, biometric dedup on, collisions detected by identification_key
    program.business_area.ingest_source = BusinessArea.IngestSource.COUNTRY_WORKSPACE_ONLY
    program.business_area.save(update_fields=["ingest_source"])
    program.collision_detector = IdentificationKeyCollisionDetector
    program.biometric_deduplication_enabled = True
    program.save(update_fields=["collision_detector", "biometric_deduplication_enabled"])

    # 2. Population (merged_rdi): household HH-KEY with member D (IND-KEY-D)
    destination_individual = IndividualFactory(
        rdi_merge_status=MergeStatusModel.MERGED,
        business_area=program.business_area,
        program=program,
        identification_key="IND-KEY-D",
        registration_data_import=merged_rdi,
        household=None,
    )
    destination_household = HouseholdFactory(
        rdi_merge_status=MergeStatusModel.MERGED,
        business_area=program.business_area,
        program=program,
        identification_key="HH-KEY",
        registration_data_import=merged_rdi,
        head_of_household=destination_individual,
        create_role=False,
    )
    destination_individual.household = destination_household
    destination_individual.save(update_fields=["household"])

    # 3. Population (merged_rdi): unrelated individual Z in another household
    population_individual = IndividualFactory(
        rdi_merge_status=MergeStatusModel.MERGED,
        business_area=program.business_area,
        program=program,
        identification_key="IND-KEY-Z",
        registration_data_import=merged_rdi,
    )

    # 4. Incoming (in_review_rdi): household HH-KEY with member S (IND-KEY-D) - collides with step 2, S takes over D
    source_individual = PendingIndividualFactory(
        rdi_merge_status=MergeStatusModel.PENDING,
        business_area=program.business_area,
        program=program,
        identification_key="IND-KEY-D",
        registration_data_import=in_review_rdi,
        household=None,
    )
    source_household = PendingHouseholdFactory(
        rdi_merge_status=MergeStatusModel.PENDING,
        business_area=program.business_area,
        program=program,
        identification_key="HH-KEY",
        registration_data_import=in_review_rdi,
        head_of_household=source_individual,
        create_role=False,
    )
    source_individual.household = source_household
    source_individual.save(update_fields=["household"])

    # 5. Dedup engine found S's photo similar to Z's
    BiometricDeduplicationEngineSimilarityPairFactory(
        program=program,
        individual1=source_individual,
        individual2=population_individual,
        similarity_score=91,
        status_code=BiometricDedupeSimilarityPair.StatusCode.STATUS_200,
    )

    RdiMergeTask().execute(str(in_review_rdi.id))

    # The collision moved the pair (S, Z) to (D, Z). D keeps registration_data_import=merged_rdi,
    # so a lookup by in_review_rdi's individuals alone would miss it.
    ticket = GrievanceTicket.objects.get(
        issue_type=GrievanceTicket.ISSUE_TYPE_BIOMETRICS_SIMILARITY,
        registration_data_import=in_review_rdi,
    )
    details = ticket.needs_adjudication_ticket_details
    assert {details.golden_records_individual_id, details.possible_duplicate_id} == {
        destination_individual.id,
        population_individual.id,
    }


@pytest.fixture
def program_with_biometric_collisions(program: Program) -> Program:
    program.business_area.ingest_source = BusinessArea.IngestSource.COUNTRY_WORKSPACE_ONLY
    program.business_area.save(update_fields=["ingest_source"])
    program.collision_detector = IdentificationKeyCollisionDetector
    program.biometric_deduplication_enabled = True
    program.save(update_fields=["collision_detector", "biometric_deduplication_enabled"])
    return program


@pytest.fixture
def population_member(program_with_biometric_collisions: Program, merged_rdi: RegistrationDataImport) -> Individual:
    """Population (merged_rdi): household HH-SELF with member D (IND-KEY-SELF)."""
    program = program_with_biometric_collisions
    individual = IndividualFactory(
        rdi_merge_status=MergeStatusModel.MERGED,
        business_area=program.business_area,
        program=program,
        identification_key="IND-KEY-SELF",
        registration_data_import=merged_rdi,
        household=None,
    )
    household = HouseholdFactory(
        rdi_merge_status=MergeStatusModel.MERGED,
        business_area=program.business_area,
        program=program,
        identification_key="HH-SELF",
        registration_data_import=merged_rdi,
        head_of_household=individual,
        create_role=False,
    )
    individual.household = household
    individual.save(update_fields=["household"])
    return individual


@pytest.fixture
def incoming_member_matching_only_itself(
    program_with_biometric_collisions: Program,
    in_review_rdi: RegistrationDataImport,
    population_member: Individual,
) -> Individual:
    """Incoming (in_review_rdi): HH-SELF again with member S (IND-KEY-SELF), whose only photo match is D."""
    program = program_with_biometric_collisions
    individual = PendingIndividualFactory(
        rdi_merge_status=MergeStatusModel.PENDING,
        business_area=program.business_area,
        program=program,
        identification_key="IND-KEY-SELF",
        registration_data_import=in_review_rdi,
        household=None,
    )
    household = PendingHouseholdFactory(
        rdi_merge_status=MergeStatusModel.PENDING,
        business_area=program.business_area,
        program=program,
        identification_key="HH-SELF",
        registration_data_import=in_review_rdi,
        head_of_household=individual,
        create_role=False,
    )
    individual.household = household
    individual.save(update_fields=["household"])
    BiometricDeduplicationEngineSimilarityPairFactory(
        program=program,
        individual1=individual,
        individual2=population_member,
        similarity_score=95,
        status_code=BiometricDedupeSimilarityPair.StatusCode.STATUS_200,
    )
    return individual


@patch("hope.apps.registration_data.services.deduplication_engine.DeduplicationEngineAPI")
def test_merge_rdi_with_collision_does_not_count_self_match_as_population_duplicate(
    deduplication_engine_api_mock: object,
    in_review_rdi: RegistrationDataImport,
    incoming_member_matching_only_itself: Individual,
) -> None:
    """S matches the photo of D, its own earlier record. The collision turns S into D, so there is no duplicate."""
    DeduplicationEngineService().store_rdi_deduplication_statistics(in_review_rdi)
    RdiMergeTask().execute(str(in_review_rdi.id))

    in_review_rdi.refresh_from_db()
    assert not GrievanceTicket.objects.filter(
        issue_type=GrievanceTicket.ISSUE_TYPE_BIOMETRICS_SIMILARITY,
        registration_data_import=in_review_rdi,
    ).exists()
    assert in_review_rdi.dedup_engine_golden_record_duplicates == 0


@pytest.fixture
def incoming_member_matching_itself_and_another_person(
    program_with_biometric_collisions: Program,
    merged_rdi: RegistrationDataImport,
    incoming_member_matching_only_itself: Individual,
) -> Individual:
    """S from incoming_member_matching_only_itself, whose photo also matches Z, an unrelated population member."""
    program = program_with_biometric_collisions
    other_individual = IndividualFactory(
        rdi_merge_status=MergeStatusModel.MERGED,
        business_area=program.business_area,
        program=program,
        identification_key="IND-KEY-OTHER",
        registration_data_import=merged_rdi,
    )
    BiometricDeduplicationEngineSimilarityPairFactory(
        program=program,
        individual1=incoming_member_matching_only_itself,
        individual2=other_individual,
        similarity_score=91,
        status_code=BiometricDedupeSimilarityPair.StatusCode.STATUS_200,
    )
    return incoming_member_matching_only_itself


@patch("hope.apps.registration_data.services.deduplication_engine.DeduplicationEngineAPI")
def test_store_rdi_deduplication_statistics_counts_colliding_member_matching_another_person(
    deduplication_engine_api_mock: object,
    in_review_rdi: RegistrationDataImport,
    incoming_member_matching_itself_and_another_person: Individual,
) -> None:
    DeduplicationEngineService().store_rdi_deduplication_statistics(in_review_rdi)

    in_review_rdi.refresh_from_db()
    assert in_review_rdi.dedup_engine_golden_record_duplicates == 1
    incoming_member_matching_itself_and_another_person.refresh_from_db()
    # only the 91% match with Z, not the 95% match with S's own earlier record
    assert [
        result["similarity_score"]
        for result in incoming_member_matching_itself_and_another_person.biometric_deduplication_golden_record_results
    ] == [91.0]


@pytest.fixture
def indexed_collision(
    program: Program,
    pending_household: tuple[Household, Individual],
    merged_household: tuple[Household, tuple[Individual, Individual]],
) -> object:
    pending_household[0].residence_status = REFUGEE
    pending_household[0].save(update_fields=["residence_status"])
    merged_household[0].residence_status = HOST
    merged_household[0].save(update_fields=["residence_status"])
    program.collision_detector = IdentificationKeyCollisionDetector
    program.save(update_fields=["collision_detector"])
    with override_config(IS_ELASTICSEARCH_ENABLED=True):
        rebuild_program_indexes(str(program.id))
        yield


def test_merge_rdi_with_collision_indexes_incoming_data_on_collided_household(
    program: Program,
    merged_household: tuple[Household, tuple[Individual, Individual]],
    in_review_rdi: RegistrationDataImport,
    indexed_collision: object,
) -> None:
    merged_household_obj, _ = merged_household

    RdiMergeTask().execute(str(in_review_rdi.id))

    household_document = get_household_doc(str(program.id)).get(id=str(merged_household_obj.id))
    assert household_document.residence_status == REFUGEE


def test_failed_merge_rdi_with_collision_restores_collided_members_in_index(
    program: Program,
    pending_household: tuple[Household, Individual],
    merged_household: tuple[Household, tuple[Individual, Individual]],
    in_review_rdi: RegistrationDataImport,
    indexed_collision: object,
) -> None:
    _, pending_individual = pending_household
    _, (_, merged_individual) = merged_household
    assert merged_individual.full_name != pending_individual.full_name

    with patch(
        "hope.apps.registration_data.tasks.rdi_merge.deduplicate_documents_for_rdi",
        side_effect=RuntimeError("merge failed"),
    ):
        with pytest.raises(RuntimeError):
            RdiMergeTask().execute(str(in_review_rdi.id))

    individual_document = get_individual_doc(str(program.id)).get(id=str(merged_individual.id))
    assert individual_document.full_name == merged_individual.full_name


def test_failed_merge_rdi_with_collision_restores_collided_household_in_index(
    program: Program,
    merged_household: tuple[Household, tuple[Individual, Individual]],
    in_review_rdi: RegistrationDataImport,
    indexed_collision: object,
) -> None:
    merged_household_obj, _ = merged_household

    with patch(
        "hope.apps.registration_data.tasks.rdi_merge.deduplicate_documents_for_rdi",
        side_effect=RuntimeError("merge failed"),
    ):
        with pytest.raises(RuntimeError):
            RdiMergeTask().execute(str(in_review_rdi.id))

    household_document = get_household_doc(str(program.id)).get(id=str(merged_household_obj.id))
    assert household_document.residence_status == HOST


def test_merge_rdi_failing_while_processing_collisions_restores_collided_members_in_index(
    program: Program,
    pending_household: tuple[Household, Individual],
    merged_household: tuple[Household, tuple[Individual, Individual]],
    in_review_rdi: RegistrationDataImport,
    indexed_collision: object,
) -> None:
    """Indexing the collided household fails right after its members were indexed with the incoming data."""
    _, pending_individual = pending_household
    _, (_, merged_individual) = merged_household
    assert merged_individual.full_name != pending_individual.full_name

    with patch.object(RdiMergeTask, "_index_households", side_effect=[RuntimeError("indexing failed"), None]):
        with pytest.raises(RuntimeError, match="indexing failed"):
            RdiMergeTask().execute(str(in_review_rdi.id))

    individual_document = get_individual_doc(str(program.id)).get(id=str(merged_individual.id))
    assert individual_document.full_name == merged_individual.full_name
