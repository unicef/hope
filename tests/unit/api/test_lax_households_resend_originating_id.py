import pytest
from rest_framework import status
from rest_framework.reverse import reverse
from rest_framework.test import APIClient

from extras.test_utils.factories import (
    APITokenFactory,
    BusinessAreaFactory,
    HouseholdFactory,
    PendingIndividualFactory,
    RegistrationDataImportFactory,
    RoleAssignmentFactory,
    RoleFactory,
    UserFactory,
)
from hope.apps.program.collision_detectors import IdentificationKeyCollisionDetector
from hope.models import PendingHousehold, Program, RegistrationDataImport
from hope.models.grant import Grant

pytestmark = pytest.mark.django_db


def test_resending_household_with_population_originating_id_is_accepted_as_collision() -> None:
    # Programme with identification-key collision detection, RDI open for LAX pushes
    business_area = BusinessAreaFactory(slug="afghanistan")
    rdi = RegistrationDataImportFactory(
        business_area=business_area,
        status=RegistrationDataImport.LOADING,
        program__status=Program.DRAFT,
    )
    program = rdi.program
    program.collision_detector = IdentificationKeyCollisionDetector
    program.save(update_fields=["collision_detector"])

    # API client with the RDI-create grant
    user = UserFactory()
    role = RoleFactory(name="API Role", permissions=[Grant.API_RDI_CREATE.name])
    RoleAssignmentFactory(user=user, role=role, business_area=business_area)
    token = APITokenFactory(user=user, grants=[Grant.API_RDI_CREATE.name])
    token.valid_for.set([business_area])
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION="Token " + token.key)

    # Population: household H1 already merged, holding originating_id API#HH-1
    household = HouseholdFactory(
        business_area=business_area,
        program=program,
        identification_key="HH-1",
        originating_id="API#HH-1",
    )

    # Country Workspace re-sends the same household: same identification_key, same originating_id
    head = PendingIndividualFactory(
        registration_data_import=rdi,
        program=program,
        business_area=business_area,
        identification_key="IND-A",
    )
    payload = {
        "head_of_household_id": head.unicef_id,
        "primary_collector_id": head.unicef_id,
        "members": [head.unicef_id],
        "identification_key": "HH-1",
        "originating_id": "API#HH-1",
    }

    response = client.post(
        reverse("api:rdi-push-lax-households", args=[business_area.slug, str(rdi.id)]),
        [payload],
        format="json",
    )

    # The collision on identification_key is found before any insert, so originating_id is never duplicated
    assert response.status_code == status.HTTP_201_CREATED
    assert response.json()["accepted"] == 1
    assert list(rdi.extra_hh_rdis.all()) == [household]
    assert not PendingHousehold.objects.filter(registration_data_import=rdi).exists()
