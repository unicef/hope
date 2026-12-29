from collections.abc import Iterator

from constance.test import override_config
import pytest

from extras.test_utils.factories import (
    HouseholdFactory,
    IndividualRoleInHouseholdFactory,
    PendingHouseholdFactory,
    PendingIndividualFactory,
    ProgramFactory,
    RegistrationDataImportFactory,
)
from hope.apps.household.const import ROLE_ALTERNATE, ROLE_PRIMARY
from hope.apps.household.services.index_management import rebuild_program_indexes
from hope.apps.program.collision_detectors import IdentificationKeyCollisionDetector
from hope.apps.registration_data.tasks.rdi_merge import RdiMergeTask
from hope.models import Household, Individual, IndividualRoleInHousehold, Program, RegistrationDataImport
from hope.models.utils import MergeStatusModel

pytestmark = [
    pytest.mark.usefixtures("django_elasticsearch_setup"),
    pytest.mark.elasticsearch,
    pytest.mark.django_db,
    pytest.mark.xdist_group(name="elasticsearch"),
]


@pytest.fixture
def program() -> Program:
    return ProgramFactory(status=Program.ACTIVE, collision_detector=IdentificationKeyCollisionDetector)


@pytest.fixture
def in_review_rdi(program: Program) -> RegistrationDataImport:
    return RegistrationDataImportFactory(
        program=program, business_area=program.business_area, status=RegistrationDataImport.IN_REVIEW
    )


@pytest.fixture
def population_household(program: Program) -> Household:
    return HouseholdFactory(
        business_area=program.business_area,
        program=program,
        identification_key="HH-1",
        head_of_household__identification_key="IND-A",
        create_role=False,
    )


@pytest.fixture
def outside_collectors(program: Program, in_review_rdi: RegistrationDataImport) -> tuple[Individual, Individual]:
    """Primary and alternate collector of incoming HH-1, neither a member of it nor holding an identification key."""
    household = PendingHouseholdFactory(
        business_area=program.business_area,
        program=program,
        registration_data_import=in_review_rdi,
        identification_key="HH-1",
        head_of_household__identification_key="IND-A",
        create_role=False,
    )
    primary = PendingIndividualFactory(
        business_area=program.business_area,
        program=program,
        registration_data_import=in_review_rdi,
        household=None,
    )
    alternate = PendingIndividualFactory(
        business_area=program.business_area,
        program=program,
        registration_data_import=in_review_rdi,
        household=None,
    )
    IndividualRoleInHouseholdFactory(
        household=household, individual=primary, role=ROLE_PRIMARY, rdi_merge_status=MergeStatusModel.PENDING
    )
    IndividualRoleInHouseholdFactory(
        household=household, individual=alternate, role=ROLE_ALTERNATE, rdi_merge_status=MergeStatusModel.PENDING
    )
    return primary, alternate


@pytest.fixture
def program_indexes(
    program: Program, population_household: Household, outside_collectors: tuple[Individual, Individual]
) -> Iterator[None]:
    with override_config(IS_ELASTICSEARCH_ENABLED=True):
        rebuild_program_indexes(str(program.id))
        yield


def test_merge_rdi_with_collision_keeps_collectors_from_outside_the_household(
    in_review_rdi: RegistrationDataImport,
    population_household: Household,
    outside_collectors: tuple[Individual, Individual],
    program_indexes: None,
) -> None:
    primary, alternate = outside_collectors

    RdiMergeTask().execute(str(in_review_rdi.id))

    roles = IndividualRoleInHousehold.objects.filter(household=population_household)
    assert set(roles.values_list("individual_id", "role", "individual__rdi_merge_status")) == {
        (primary.id, ROLE_PRIMARY, MergeStatusModel.MERGED),
        (alternate.id, ROLE_ALTERNATE, MergeStatusModel.MERGED),
    }
