import datetime as dt

from django.db import IntegrityError
import pytest

from extras.test_utils.factories import (
    BusinessAreaFactory,
    HouseholdFactory,
    IndividualFactory,
    PendingHouseholdFactory,
    PendingIndividualFactory,
    ProgramFactory,
    RegistrationDataImportFactory,
)
from hope.apps.program.collision_detectors import IdentificationKeyCollisionDetector
from hope.apps.registration_data.tasks.rdi_merge import RdiMergeTask
from hope.models import Individual, Program, RegistrationDataImport
from hope.models.utils import MergeStatusModel

pytestmark = [
    pytest.mark.usefixtures("django_elasticsearch_setup"),
    pytest.mark.elasticsearch,
    pytest.mark.django_db,
    pytest.mark.xdist_group(name="elasticsearch"),
]


@pytest.mark.parametrize("carl_withdrawn", [False, True], ids=["carl_active_in_h2", "carl_withdrawn_in_h2"])
def test_merge_fails_when_incoming_member_already_lives_in_another_household(carl_withdrawn: bool) -> None:
    # Programme with identification-key collision detection
    business_area = BusinessAreaFactory(slug="afghanistan", name="Afghanistan")
    program = ProgramFactory(
        status=Program.ACTIVE,
        business_area=business_area,
        collision_detector=IdentificationKeyCollisionDetector,
    )
    merged_rdi = RegistrationDataImportFactory(program=program, status=RegistrationDataImport.MERGED)
    merged = {
        "business_area": business_area,
        "program": program,
        "registration_data_import": merged_rdi,
        "rdi_merge_status": MergeStatusModel.MERGED,
        "household": None,
        "birth_date": dt.date(1990, 1, 1),
    }

    # Population: H1 (HH-1) = Anna + Bob, H2 (HH-2) = Carl
    anna = IndividualFactory(full_name="Anna", identification_key="IND-A", **merged)
    bob = IndividualFactory(full_name="Bob", identification_key="IND-B", **merged)
    h1 = HouseholdFactory(
        identification_key="HH-1",
        head_of_household=anna,
        business_area=business_area,
        program=program,
        registration_data_import=merged_rdi,
        rdi_merge_status=MergeStatusModel.MERGED,
        create_role=False,
    )
    Individual.objects.filter(pk__in=[anna.pk, bob.pk]).update(household=h1)

    carl = IndividualFactory(full_name="Carl", identification_key="IND-C", **merged)
    h2 = HouseholdFactory(
        identification_key="HH-2",
        head_of_household=carl,
        business_area=business_area,
        program=program,
        registration_data_import=merged_rdi,
        rdi_merge_status=MergeStatusModel.MERGED,
        create_role=False,
    )
    Individual.objects.filter(pk=carl.pk).update(household=h2, withdrawn=carl_withdrawn)

    # Incoming API upload: HH-1 now has Anna, Bob and Carl (Carl moved in with Anna)
    new_rdi = RegistrationDataImportFactory(program=program, status=RegistrationDataImport.IN_REVIEW)
    pending = {
        "business_area": business_area,
        "program": program,
        "registration_data_import": new_rdi,
        "rdi_merge_status": MergeStatusModel.PENDING,
        "household": None,
        "birth_date": dt.date(1990, 1, 1),
    }
    incoming_anna = PendingIndividualFactory(full_name="Anna", identification_key="IND-A", **pending)
    incoming_bob = PendingIndividualFactory(full_name="Bob", identification_key="IND-B", **pending)
    incoming_carl = PendingIndividualFactory(full_name="Carl", identification_key="IND-C", **pending)
    incoming_hh1 = PendingHouseholdFactory(
        identification_key="HH-1",
        head_of_household=incoming_anna,
        business_area=business_area,
        program=program,
        registration_data_import=new_rdi,
        rdi_merge_status=MergeStatusModel.PENDING,
        create_role=False,
    )
    Individual.all_objects.filter(pk__in=[incoming_anna.pk, incoming_bob.pk, incoming_carl.pk]).update(
        household=incoming_hh1
    )

    # HH-1 collides with H1; members are matched only inside H1, so IND-C is added as a new person
    # while Carl with IND-C is still a merged row in H2 -> unique (identification_key, program) violated
    with pytest.raises(IntegrityError, match="identification_key_ind_unique_constraint"):
        RdiMergeTask().execute(str(new_rdi.id))
