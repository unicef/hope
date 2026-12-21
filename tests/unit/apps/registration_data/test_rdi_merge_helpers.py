"""Tests for RdiMergeTask extracted helpers."""

from unittest.mock import MagicMock, patch
import uuid

import pytest

from extras.test_utils.factories import (
    BusinessAreaFactory,
    HouseholdFactory,
    PendingDocumentFactory,
    PendingHouseholdFactory,
    PendingIndividualFactory,
    ProgramFactory,
    RegistrationDataImportFactory,
)
from hope.apps.registration_data.tasks.rdi_merge import RdiMergeTask
from hope.models import (
    BusinessArea,
    Document,
    PendingHousehold,
    PendingIndividual,
    Program,
    RegistrationDataImport,
)
from hope.models.utils import MergeStatusModel

pytestmark = pytest.mark.django_db


@pytest.fixture
def business_area() -> BusinessArea:
    return BusinessAreaFactory(name="Afghanistan", slug="afghanistan")


@pytest.fixture
def program(business_area: BusinessArea) -> Program:
    return ProgramFactory(business_area=business_area)


@pytest.fixture
def rdi(program: Program) -> RegistrationDataImport:
    return RegistrationDataImportFactory(
        program=program,
        business_area=program.business_area,
        status=RegistrationDataImport.IN_REVIEW,
    )


@pytest.fixture
def pending_household(rdi: RegistrationDataImport) -> PendingHousehold:
    return PendingHouseholdFactory(
        registration_data_import=rdi,
        program=rdi.program,
        business_area=rdi.business_area,
    )


@pytest.fixture
def pending_individual(rdi: RegistrationDataImport, pending_household: PendingHousehold) -> PendingIndividual:
    return PendingIndividualFactory(
        registration_data_import=rdi,
        program=rdi.program,
        business_area=rdi.business_area,
        household=pending_household,
    )


@pytest.fixture
def pending_document(pending_individual, rdi):
    return PendingDocumentFactory(individual=pending_individual, program=rdi.program)


@pytest.fixture
def target_household(rdi):
    return HouseholdFactory(business_area=rdi.business_area, program=rdi.program, registration_data_import=rdi)


def test_update_merge_statuses_sets_merged_on_all_models(
    rdi: RegistrationDataImport,
    pending_household: PendingHousehold,
    pending_individual: PendingIndividual,
    pending_document,
) -> None:
    task = RdiMergeTask()
    task._update_merge_statuses([pending_household.id], [pending_individual.id])

    pending_household.refresh_from_db()
    pending_individual.refresh_from_db()
    assert pending_household.rdi_merge_status == MergeStatusModel.MERGED
    assert pending_individual.rdi_merge_status == MergeStatusModel.MERGED
    assert Document.all_objects.filter(
        individual=pending_individual,
        rdi_merge_status=MergeStatusModel.MERGED,
    ).exists()


def test_clear_cache_deletes_matching_keys(business_area: BusinessArea) -> None:
    mock_cache = MagicMock()
    mock_cache.keys.return_value = [
        f"count_{business_area.slug}_HouseholdNodeConnection_abc",
        f"count_{business_area.slug}_IndividualNodeConnection_xyz",
        "unrelated_key",
    ]

    task = RdiMergeTask()
    with patch("hope.apps.registration_data.tasks.rdi_merge.cache", mock_cache):
        task._clear_cache(business_area.slug)

    assert mock_cache.delete.call_count == 2
    mock_cache.delete.assert_any_call(f"count_{business_area.slug}_HouseholdNodeConnection_abc")
    mock_cache.delete.assert_any_call(f"count_{business_area.slug}_IndividualNodeConnection_xyz")


def test_clear_cache_suppresses_connection_error(business_area: BusinessArea) -> None:
    mock_cache = MagicMock()
    mock_cache.keys.side_effect = ConnectionError("Redis down")

    task = RdiMergeTask()
    with patch("hope.apps.registration_data.tasks.rdi_merge.cache", mock_cache):
        # Should not raise
        task._clear_cache(business_area.slug)


# --- _process_collisions ---


def test_process_collisions_with_collision_detected(
    rdi: RegistrationDataImport,
    pending_household: PendingHousehold,
    target_household,
) -> None:
    mock_collision_detector = MagicMock()
    mock_collision_detector.detect_collision.return_value = target_household.id

    task = RdiMergeTask()
    with patch.object(
        type(rdi.program), "collision_detector", new_callable=lambda: property(lambda self: mock_collision_detector)
    ):
        households_to_merge_ids, household_ids_to_exclude, collided_ids = task._detect_collisions(
            rdi, [pending_household.id]
        )
        task._process_collisions(rdi, household_ids_to_exclude, collided_ids)

    assert households_to_merge_ids == []
    assert household_ids_to_exclude == [pending_household.id]
    assert collided_ids == [target_household.id]
    mock_collision_detector.update_household.assert_called_once_with(pending_household)
    target_household.refresh_from_db()
    assert rdi in target_household.extra_rdis.all()


@pytest.fixture
def pending_household_with_kobo(rdi: RegistrationDataImport) -> PendingHousehold:
    import datetime as dt

    return PendingHouseholdFactory(
        registration_data_import=rdi,
        program=rdi.program,
        business_area=rdi.business_area,
        kobo_submission_uuid=uuid.uuid4(),
        detail_id="asset123",
        kobo_submission_time=dt.datetime(2024, 1, 1, tzinfo=dt.timezone.utc),
    )


def test_create_kobo_submissions_with_valid_kobo_data(
    rdi: RegistrationDataImport, pending_household_with_kobo: PendingHousehold
):
    from hope.models import KoboImportedSubmission

    task = RdiMergeTask()
    households = PendingHousehold.objects.filter(id=pending_household_with_kobo.id)
    result = task._create_kobo_submissions(households, rdi)
    assert len(result) == 1
    assert KoboImportedSubmission.objects.filter(registration_data_import=rdi).exists()


def test_detect_collisions_no_collision_detected(
    rdi: RegistrationDataImport,
    pending_household: PendingHousehold,
) -> None:
    """When detect_collision returns None, household is NOT excluded and stays in merge list."""
    mock_collision_detector = MagicMock()
    mock_collision_detector.detect_collision.return_value = None

    task = RdiMergeTask()
    with patch.object(
        type(rdi.program), "collision_detector", new_callable=lambda: property(lambda self: mock_collision_detector)
    ):
        households_to_merge_ids, household_ids_to_exclude, collided_ids = task._detect_collisions(
            rdi, [pending_household.id]
        )

    assert households_to_merge_ids == [pending_household.id]
    assert household_ids_to_exclude == []
    assert collided_ids == []


def test_update_household_collections_skips_household_without_unicef_id(
    rdi: RegistrationDataImport,
) -> None:
    """Households with no unicef_id are skipped (guard clause)."""
    household_no_id = PendingHouseholdFactory(
        registration_data_import=rdi,
        program=rdi.program,
        business_area=rdi.business_area,
        unicef_id="",
    )
    household_with_id = PendingHouseholdFactory(
        registration_data_import=rdi,
        program=rdi.program,
        business_area=rdi.business_area,
        unicef_id="HH-TEST-001",
    )
    task = RdiMergeTask()
    households = PendingHousehold.objects.filter(id__in=[household_no_id.id, household_with_id.id])
    task._update_household_collections(households, rdi)

    household_no_id.refresh_from_db()
    assert household_no_id.household_collection is None
