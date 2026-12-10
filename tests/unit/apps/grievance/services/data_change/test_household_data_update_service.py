import datetime as dt
from typing import Any

from django.test import TestCase
from django.utils import timezone
import pytest
from rest_framework.exceptions import ValidationError

from extras.test_utils.factories import (
    AreaFactory,
    AreaTypeFactory,
    CountryFactory,
    CurrencyFactory,
    FacilityFactory,
    FlexibleAttributeFactory,
    GrievanceTicketFactory,
    HouseholdFactory,
    IndividualFactory,
    ProgramFactory,
    TicketHouseholdDataUpdateDetailsFactory,
    UserFactory,
)
from hope.apps.grievance.models import GrievanceTicket
from hope.apps.grievance.services.data_change.household_data_update_service import HouseholdDataUpdateService
from hope.apps.grievance.services.data_change.utils import apply_admin_area_changes
from hope.apps.household.api.caches import get_household_list_program_key
from hope.apps.household.const import ROLE_ALTERNATE
from hope.models import Currency, FlexibleAttribute, Household, IndividualRoleInHousehold, Program, User
from hope.models.utils import MergeStatusModel

pytestmark = pytest.mark.django_db


@pytest.fixture
def program() -> Program:
    return ProgramFactory(status=Program.ACTIVE, name="program afghanistan 1")


@pytest.fixture
def user() -> User:
    return UserFactory()


@pytest.fixture
def role_context(program: Program) -> dict[str, Any]:
    household = HouseholdFactory(program=program, business_area=program.business_area, create_role=False)
    individual = IndividualFactory(
        household=household,
        program=program,
        business_area=program.business_area,
        registration_data_import=household.registration_data_import,
    )
    household.head_of_household = individual
    household.save(update_fields=["head_of_household"])
    IndividualRoleInHousehold.objects.create(
        household=household,
        individual=individual,
        role=ROLE_ALTERNATE,
        rdi_merge_status=MergeStatusModel.MERGED,
    )
    grievance_ticket = GrievanceTicketFactory(
        category=GrievanceTicket.CATEGORY_DATA_CHANGE,
        issue_type=GrievanceTicket.ISSUE_TYPE_HOUSEHOLD_DATA_CHANGE_DATA_UPDATE,
        business_area=program.business_area,
    )
    return {"individual": individual, "household": household, "grievance_ticket": grievance_ticket}


@pytest.fixture
def household_with_previous_values(program: Program) -> Any:
    return HouseholdFactory(
        program=program,
        business_area=program.business_area,
        create_role=False,
        start=timezone.make_aware(dt.datetime(2022, 1, 1)),
        country=CountryFactory(iso_code3="POL"),
        admin1=AreaFactory(p_code="AF9999"),
        facility=FacilityFactory(
            name="Old Clinic", business_area=program.business_area, admin_area=AreaFactory(p_code="AF0001")
        ),
        consent_sign="consent/old-signature.jpg",
    )


@pytest.fixture
def data_change_ticket(program: Program) -> Any:
    return GrievanceTicketFactory(
        category=GrievanceTicket.CATEGORY_DATA_CHANGE,
        issue_type=GrievanceTicket.ISSUE_TYPE_HOUSEHOLD_DATA_CHANGE_DATA_UPDATE,
        business_area=program.business_area,
    )


@pytest.fixture
def empty_ticket_details(data_change_ticket: Any, household_with_previous_values: Any) -> Any:
    return TicketHouseholdDataUpdateDetailsFactory(
        ticket=data_change_ticket,
        household=household_with_previous_values,
        household_data={},
    )


@pytest.fixture
def ticket_details_with_requested_data(data_change_ticket: Any, household_with_previous_values: Any) -> Any:
    return TicketHouseholdDataUpdateDetailsFactory(
        ticket=data_change_ticket,
        household=household_with_previous_values,
        household_data={"village": {"value": "Test Village", "approve_status": False}},
    )


@pytest.fixture
def household(program: Program) -> Any:
    return HouseholdFactory(program=program, business_area=program.business_area, create_role=False)


@pytest.fixture
def household_ticket_details(program: Program, household: Any) -> Any:
    return TicketHouseholdDataUpdateDetailsFactory(
        household=household,
        ticket__business_area=program.business_area,
        ticket__category=GrievanceTicket.CATEGORY_DATA_CHANGE,
        ticket__issue_type=GrievanceTicket.ISSUE_TYPE_HOUSEHOLD_DATA_CHANGE_DATA_UPDATE,
        ticket__status=GrievanceTicket.STATUS_FOR_APPROVAL,
        household_data={},
    )


@pytest.fixture
def kabul_clinic(program: Program) -> Any:
    return FacilityFactory(
        name="Kabul Clinic", business_area=program.business_area, admin_area=AreaFactory(p_code="AF01")
    )


@pytest.fixture
def kabul_clinic_in_other_area(program: Program) -> Any:
    # FacilityFactory get_or_creates on (name, business_area), so a same-named facility is built and saved directly
    facility = FacilityFactory.build(
        name="Kabul Clinic", business_area=program.business_area, admin_area=AreaFactory(p_code="AF02")
    )
    facility.save()
    return facility


@pytest.fixture
def household_at_kabul_clinic(household: Any, kabul_clinic: Any) -> Any:
    household.facility = kabul_clinic
    household.save(update_fields=["facility"])
    return household


@pytest.fixture
def household_with_flex_fields(program: Program) -> Any:
    FlexibleAttributeFactory(
        name="hh_total_eligible_ind_h_f",
        type=FlexibleAttribute.INTEGER,
        associated_with=FlexibleAttribute.ASSOCIATED_WITH_HOUSEHOLD,
    )
    FlexibleAttributeFactory(
        name="total_dwellers_h_f",
        type=FlexibleAttribute.INTEGER,
        associated_with=FlexibleAttribute.ASSOCIATED_WITH_HOUSEHOLD,
    )
    return HouseholdFactory(
        program=program,
        business_area=program.business_area,
        create_role=False,
        flex_fields={"hh_total_eligible_ind_h_f": 1, "total_dwellers_h_f": 3, "living_situation_h_f": "renter"},
    )


@pytest.fixture
def flex_fields_ticket_details(program: Program, household_with_flex_fields: Any) -> Any:
    return TicketHouseholdDataUpdateDetailsFactory(
        household=household_with_flex_fields,
        ticket__business_area=program.business_area,
        ticket__category=GrievanceTicket.CATEGORY_DATA_CHANGE,
        ticket__issue_type=GrievanceTicket.ISSUE_TYPE_HOUSEHOLD_DATA_CHANGE_DATA_UPDATE,
        ticket__status=GrievanceTicket.STATUS_FOR_APPROVAL,
        household_data={
            "flex_fields": {
                # the value is stored as a string when it comes from the API form
                "hh_total_eligible_ind_h_f": {"value": "2", "previous_value": 1, "approve_status": True},
                "total_dwellers_h_f": {"value": 5, "previous_value": 3, "approve_status": False},
            },
        },
    )


@pytest.fixture
def household_with_image_flex_field(program: Program) -> Any:
    FlexibleAttributeFactory(
        name="hh_photo_h_f",
        type=FlexibleAttribute.IMAGE,
        associated_with=FlexibleAttribute.ASSOCIATED_WITH_HOUSEHOLD,
    )
    return HouseholdFactory(program=program, business_area=program.business_area, create_role=False, flex_fields={})


@pytest.fixture
def image_flex_field_ticket_details(program: Program, household_with_image_flex_field: Any) -> Any:
    return TicketHouseholdDataUpdateDetailsFactory(
        household=household_with_image_flex_field,
        ticket__business_area=program.business_area,
        ticket__category=GrievanceTicket.CATEGORY_DATA_CHANGE,
        ticket__issue_type=GrievanceTicket.ISSUE_TYPE_HOUSEHOLD_DATA_CHANGE_DATA_UPDATE,
        ticket__status=GrievanceTicket.STATUS_FOR_APPROVAL,
        household_data={},
    )


def test_save_datetime_field_records_previous_value_as_isoformat(
    household_with_previous_values: Any, data_change_ticket: Any
) -> None:
    extras = {
        "issue_type": {
            "household_data_update_issue_type_extras": {
                "household": household_with_previous_values,
                "household_data": {"start": dt.date(2023, 1, 5)},
            }
        }
    }

    service = HouseholdDataUpdateService(grievance_ticket=data_change_ticket, extras=extras)
    ticket = service.save()[0]

    details = ticket.ticket_details
    assert details.household_data == {
        "start": {
            "value": "2023-01-05",
            "approve_status": False,
            "previous_value": household_with_previous_values.start.isoformat(),
        },
        "flex_fields": {},
    }


def test_update_datetime_field_records_previous_value_as_isoformat(
    household_with_previous_values: Any, empty_ticket_details: Any
) -> None:
    update_extras = {
        "household_data_update_issue_type_extras": {
            "household": household_with_previous_values,
            "household_data": {"start": dt.date(2023, 1, 5)},
        }
    }

    service = HouseholdDataUpdateService(grievance_ticket=empty_ticket_details.ticket, extras=update_extras)
    ticket = service.update()

    details = ticket.ticket_details
    assert details.household_data == {
        "start": {
            "value": "2023-01-05",
            "approve_status": False,
            "previous_value": household_with_previous_values.start.isoformat(),
        },
        "flex_fields": {},
    }


def test_update_country_field_records_previous_value_as_iso_code3(
    household_with_previous_values: Any, empty_ticket_details: Any
) -> None:
    update_extras = {
        "household_data_update_issue_type_extras": {
            "household": household_with_previous_values,
            "household_data": {"country": "AGO"},
        }
    }

    service = HouseholdDataUpdateService(grievance_ticket=empty_ticket_details.ticket, extras=update_extras)
    ticket = service.update()

    details = ticket.ticket_details
    assert details.household_data == {
        "country": {"value": "AGO", "approve_status": False, "previous_value": "POL"},
        "flex_fields": {},
    }


def test_save_records_previous_facility_and_consent_sign(
    household_with_previous_values: Any, data_change_ticket: Any
) -> None:
    extras = {
        "issue_type": {
            "household_data_update_issue_type_extras": {
                "household": household_with_previous_values,
                "household_data": {
                    "facility": "Kabul Clinic",
                    "facility_admin_area": "AF0002",
                    "consent_sign": None,
                },
            }
        }
    }

    service = HouseholdDataUpdateService(grievance_ticket=data_change_ticket, extras=extras)
    ticket = service.save()[0]

    details = ticket.ticket_details
    assert details.household_data == {
        "facility": {"value": "Kabul Clinic", "approve_status": False, "previous_value": "OLD CLINIC"},
        "facility_admin_area": {"value": "AF0002", "approve_status": False, "previous_value": "AF0001"},
        "consent_sign": {"value": "", "approve_status": False, "previous_value": "consent/old-signature.jpg"},
        "flex_fields": {},
    }


def test_update_records_previous_facility_and_consent_sign(
    household_with_previous_values: Any, empty_ticket_details: Any
) -> None:
    update_extras = {
        "household_data_update_issue_type_extras": {
            "household": household_with_previous_values,
            "household_data": {
                "facility": "Kabul Clinic",
                "facility_admin_area": "AF0002",
                "consent_sign": None,
            },
        }
    }

    service = HouseholdDataUpdateService(grievance_ticket=empty_ticket_details.ticket, extras=update_extras)
    ticket = service.update()

    details = ticket.ticket_details
    assert details.household_data == {
        "facility": {"value": "Kabul Clinic", "approve_status": False, "previous_value": "OLD CLINIC"},
        "facility_admin_area": {"value": "AF0002", "approve_status": False, "previous_value": "AF0001"},
        "consent_sign": {"value": "", "approve_status": False, "previous_value": "consent/old-signature.jpg"},
        "flex_fields": {},
    }


def test_save_stores_household_image_flex_field_under_its_storage_name(
    household_with_image_flex_field: Any, data_change_ticket: Any
) -> None:
    extras = {
        "issue_type": {
            "household_data_update_issue_type_extras": {
                "household": household_with_image_flex_field,
                "household_data": {"flex_fields": {"hh_photo_h_f": "/api/uploads/house%20front.jpg"}},
            }
        }
    }

    service = HouseholdDataUpdateService(grievance_ticket=data_change_ticket, extras=extras)
    ticket = service.save()[0]

    assert ticket.ticket_details.household_data == {
        "flex_fields": {"hh_photo_h_f": {"value": "house front.jpg", "approve_status": False, "previous_value": None}},
    }


def test_update_stores_household_image_flex_field_under_its_storage_name(
    household_with_image_flex_field: Any, image_flex_field_ticket_details: Any
) -> None:
    update_extras = {
        "household_data_update_issue_type_extras": {
            "household": household_with_image_flex_field,
            "household_data": {"flex_fields": {"hh_photo_h_f": "/api/uploads/house%20front.jpg"}},
        }
    }

    service = HouseholdDataUpdateService(grievance_ticket=image_flex_field_ticket_details.ticket, extras=update_extras)
    ticket = service.update()

    assert ticket.ticket_details.household_data == {
        "flex_fields": {"hh_photo_h_f": {"value": "house front.jpg", "approve_status": False, "previous_value": None}},
    }


def test_update_without_extras_keeps_requested_data(ticket_details_with_requested_data: Any) -> None:
    service = HouseholdDataUpdateService(grievance_ticket=ticket_details_with_requested_data.ticket, extras={})

    ticket = service.update()

    assert ticket.ticket_details.household_data == {"village": {"value": "Test Village", "approve_status": False}}


def test_update_with_empty_extras_keeps_requested_data(ticket_details_with_requested_data: Any) -> None:
    service = HouseholdDataUpdateService(
        grievance_ticket=ticket_details_with_requested_data.ticket,
        extras={"household_data_update_issue_type_extras": {}},
    )

    ticket = service.update()

    assert ticket.ticket_details.household_data == {"village": {"value": "Test Village", "approve_status": False}}


def test_close_resolves_country_and_country_origin_from_iso_codes() -> None:
    country = CountryFactory(iso_code3="POL")
    country_origin = CountryFactory(iso_code3="UKR")
    household = HouseholdFactory(create_role=False)
    ticket_details = TicketHouseholdDataUpdateDetailsFactory(
        household=household,
        household_data={
            "country": {"value": "POL", "approve_status": True},
            "country_origin": {"value": "UKR", "approve_status": True},
        },
    )
    ticket = ticket_details.ticket
    ticket.save()

    service = HouseholdDataUpdateService(ticket, {})
    service.close(UserFactory())
    household.refresh_from_db()

    assert household.country == country
    assert household.country_origin == country_origin


def test_update_roles_new_create_ticket(role_context: dict[str, Any]) -> None:
    individual = role_context["individual"]
    household = role_context["household"]
    grievance_ticket = role_context["grievance_ticket"]
    extras = {
        "issue_type": {
            "household_data_update_issue_type_extras": {
                "household": household,
                "household_data": {
                    "country": "AGO",
                    "flex_fields": {},
                    "roles": [{"individual": individual, "new_role": "PRIMARY"}],
                },
            }
        }
    }
    service = HouseholdDataUpdateService(grievance_ticket=grievance_ticket, extras=extras)
    ticket = service.save()[0]
    details = ticket.ticket_details
    expected_dict = {
        "roles": [
            {
                "value": "PRIMARY",
                "individual_id": str(individual.id),
                "full_name": individual.full_name,
                "unicef_id": individual.unicef_id,
                "approve_status": False,
                "previous_value": "ALTERNATE",
            }
        ],
        "country": {"value": "AGO", "approve_status": False, "previous_value": None},
        "flex_fields": {},
    }
    assert details.household_data == expected_dict


def test_update_roles_new_update_ticket_add_new_role(role_context: dict[str, Any]) -> None:
    individual = role_context["individual"]
    household = role_context["household"]
    grievance_ticket = role_context["grievance_ticket"]
    extras = {
        "issue_type": {
            "household_data_update_issue_type_extras": {
                "household": household,
                "household_data": {
                    "country": "AGO",
                    "flex_fields": {},
                    "roles": [],
                },
            }
        }
    }
    service = HouseholdDataUpdateService(grievance_ticket=grievance_ticket, extras=extras)
    ticket = service.save()[0]
    details = ticket.ticket_details
    expected_dict = {
        "country": {"value": "AGO", "approve_status": False, "previous_value": None},
        "flex_fields": {},
    }
    assert details.household_data == expected_dict

    update_extras = {
        "household_data_update_issue_type_extras": {
            "household": household,
            "household_data": {
                "country": "AGO",
                "flex_fields": {},
                "roles": [{"new_role": "ALTERNATE", "individual": individual}],
            },
        }
    }
    service = HouseholdDataUpdateService(grievance_ticket=grievance_ticket, extras=update_extras)
    ticket = service.update()
    details = ticket.ticket_details
    expected_dict = {
        "roles": [
            {
                "value": "ALTERNATE",
                "individual_id": str(individual.id),
                "full_name": individual.full_name,
                "unicef_id": individual.unicef_id,
                "approve_status": False,
                "previous_value": "ALTERNATE",
            }
        ],
        "country": {"value": "AGO", "approve_status": False, "previous_value": None},
        "flex_fields": {},
    }
    assert details.household_data == expected_dict


def test_update_roles_new_update_ticket_update_role(role_context: dict[str, Any]) -> None:
    individual = role_context["individual"]
    household = role_context["household"]
    grievance_ticket = role_context["grievance_ticket"]
    extras = {
        "issue_type": {
            "household_data_update_issue_type_extras": {
                "household": household,
                "household_data": {
                    "country": "AGO",
                    "flex_fields": {},
                    "roles": [{"individual": individual, "new_role": "ALTERNATE"}],
                },
            }
        }
    }
    service = HouseholdDataUpdateService(grievance_ticket=grievance_ticket, extras=extras)
    ticket = service.save()[0]
    details = ticket.ticket_details
    expected_dict = {
        "roles": [
            {
                "value": "ALTERNATE",
                "individual_id": str(individual.id),
                "full_name": individual.full_name,
                "unicef_id": individual.unicef_id,
                "approve_status": False,
                "previous_value": "ALTERNATE",
            }
        ],
        "country": {"value": "AGO", "approve_status": False, "previous_value": None},
        "flex_fields": {},
    }
    assert details.household_data == expected_dict

    update_extras = {
        "household_data_update_issue_type_extras": {
            "household": household,
            "household_data": {
                "country": "AGO",
                "flex_fields": {},
                "roles": [{"new_role": "PRIMARY", "individual": individual}],
            },
        }
    }
    service = HouseholdDataUpdateService(grievance_ticket=grievance_ticket, extras=update_extras)
    ticket = service.update()
    details = ticket.ticket_details
    expected_dict = {
        "roles": [
            {
                "value": "PRIMARY",
                "individual_id": str(individual.id),
                "full_name": individual.full_name,
                "unicef_id": individual.unicef_id,
                "approve_status": False,
                "previous_value": "ALTERNATE",
            }
        ],
        "country": {"value": "AGO", "approve_status": False, "previous_value": None},
        "flex_fields": {},
    }
    assert details.household_data == expected_dict


def test_update_roles_new_approve_ticket(role_context: dict[str, Any]) -> None:
    individual = role_context["individual"]
    household = role_context["household"]
    grievance_ticket = role_context["grievance_ticket"]
    extras = {
        "issue_type": {
            "household_data_update_issue_type_extras": {
                "household": household,
                "household_data": {
                    "country": "AGO",
                    "flex_fields": {},
                    "roles": [{"individual": individual, "new_role": "PRIMARY"}],
                },
            }
        }
    }
    service = HouseholdDataUpdateService(grievance_ticket=grievance_ticket, extras=extras)
    ticket = service.save()[0]
    details = ticket.ticket_details
    expected_dict = {
        "roles": [
            {
                "value": "PRIMARY",
                "individual_id": str(individual.id),
                "full_name": individual.full_name,
                "unicef_id": individual.unicef_id,
                "approve_status": False,
                "previous_value": "ALTERNATE",
            }
        ],
        "country": {"value": "AGO", "approve_status": False, "previous_value": None},
        "flex_fields": {},
    }
    assert details.household_data == expected_dict


def test_close_household_update_new_roles(program: Program, user: User) -> None:
    household = HouseholdFactory(program=program, business_area=program.business_area, create_role=False)
    first_individual = IndividualFactory(
        household=household,
        program=program,
        business_area=program.business_area,
        registration_data_import=household.registration_data_import,
    )
    household.head_of_household = first_individual
    household.save(update_fields=["head_of_household"])
    second_individual = IndividualFactory(
        program=program,
        household=household,
        business_area=program.business_area,
        registration_data_import=household.registration_data_import,
    )
    IndividualRoleInHousehold.objects.create(
        household=household,
        individual=first_individual,
        role=ROLE_ALTERNATE,
        rdi_merge_status=MergeStatusModel.MERGED,
    )
    household_data_change_grv_new = GrievanceTicketFactory(
        category=GrievanceTicket.CATEGORY_DATA_CHANGE,
        issue_type=GrievanceTicket.ISSUE_TYPE_HOUSEHOLD_DATA_CHANGE_DATA_UPDATE,
        business_area=program.business_area,
        status=GrievanceTicket.STATUS_FOR_APPROVAL,
    )
    details = TicketHouseholdDataUpdateDetailsFactory(
        ticket=household_data_change_grv_new,
        household=household,
        household_data={
            "village": {
                "value": "Test new",
                "approve_status": True,
            },
            "flex_fields": {},
            "roles": [
                {
                    "value": "PRIMARY",
                    "individual_id": str(first_individual.id),
                    "approve_status": True,
                    "full_name": first_individual.full_name,
                    "unicef_id": first_individual.unicef_id,
                    "previous_value": "ALTERNATE",
                },
                {
                    "value": "ALTERNATE",
                    "individual_id": str(second_individual.id),
                    "approve_status": True,
                    "full_name": second_individual.full_name,
                    "unicef_id": second_individual.unicef_id,
                    "previous_value": "-",
                },
            ],
        },
    )
    assert IndividualRoleInHousehold.objects.filter(household=household).count() == 1
    assert IndividualRoleInHousehold.objects.get(individual=first_individual).role == "ALTERNATE"

    service = HouseholdDataUpdateService(grievance_ticket=household_data_change_grv_new, extras=details.household_data)
    service.close(user)

    assert IndividualRoleInHousehold.objects.filter(household=household).count() == 2
    assert IndividualRoleInHousehold.objects.get(individual=first_individual).role == "PRIMARY"
    assert IndividualRoleInHousehold.objects.get(individual=second_individual).role == "ALTERNATE"


def test_close_household_update_invalidates_cache(program: Program, user: User) -> None:
    household = HouseholdFactory(program=program, business_area=program.business_area, create_role=False)
    ticket_details = TicketHouseholdDataUpdateDetailsFactory(
        household=household,
        ticket__business_area=program.business_area,
        ticket__category=GrievanceTicket.CATEGORY_DATA_CHANGE,
        ticket__issue_type=GrievanceTicket.ISSUE_TYPE_HOUSEHOLD_DATA_CHANGE_DATA_UPDATE,
        ticket__status=GrievanceTicket.STATUS_FOR_APPROVAL,
        household_data={
            "village": {"value": "New Village", "approve_status": True},
            "flex_fields": {},
        },
    )

    hh_cache_before = get_household_list_program_key(program.id)

    service = HouseholdDataUpdateService(grievance_ticket=ticket_details.ticket, extras=ticket_details.household_data)
    with TestCase.captureOnCommitCallbacks(execute=True):
        service.close(user)

    assert get_household_list_program_key(program.id) > hh_cache_before


def test_close_household_update_applies_only_approved_flex_fields(
    household_with_flex_fields: Any, flex_fields_ticket_details: Any, user: User
) -> None:
    service = HouseholdDataUpdateService(grievance_ticket=flex_fields_ticket_details.ticket, extras={})
    with TestCase.captureOnCommitCallbacks(execute=True):
        service.close(user)

    household_with_flex_fields.refresh_from_db()
    assert household_with_flex_fields.flex_fields == {
        "hh_total_eligible_ind_h_f": 2,
        "total_dwellers_h_f": 3,
        "living_situation_h_f": "renter",
    }


def test_close_household_update_applies_approved_facility(
    household: Any, household_ticket_details: Any, kabul_clinic: Any, user: User
) -> None:
    household_ticket_details.household_data = {
        "facility": {"value": "Kabul Clinic", "previous_value": None, "approve_status": True}
    }
    household_ticket_details.save()

    service = HouseholdDataUpdateService(household_ticket_details.ticket, {})
    service.close(user)

    household.refresh_from_db()
    assert household.facility == kabul_clinic


def test_close_household_update_resolves_facility_by_name_and_admin_area(
    household: Any,
    household_ticket_details: Any,
    kabul_clinic: Any,
    kabul_clinic_in_other_area: Any,
    user: User,
) -> None:
    household_ticket_details.household_data = {
        "facility": {"value": "Kabul Clinic", "previous_value": None, "approve_status": True},
        "facility_admin_area": {"value": "AF02", "previous_value": None, "approve_status": True},
    }
    household_ticket_details.save()

    service = HouseholdDataUpdateService(household_ticket_details.ticket, {})
    service.close(user)

    household.refresh_from_db()
    assert household.facility == kabul_clinic_in_other_area


def test_close_household_update_rejects_ambiguous_facility_name(
    household_ticket_details: Any, kabul_clinic: Any, kabul_clinic_in_other_area: Any, user: User
) -> None:
    household_ticket_details.household_data = {
        "facility": {"value": "Kabul Clinic", "previous_value": None, "approve_status": True}
    }
    household_ticket_details.save()

    service = HouseholdDataUpdateService(household_ticket_details.ticket, {})

    with pytest.raises(ValidationError, match="Kabul Clinic does not match exactly one facility"):
        service.close(user)


def test_close_household_update_moves_facility_to_approved_admin_area(
    household_at_kabul_clinic: Any, household_ticket_details: Any, kabul_clinic_in_other_area: Any, user: User
) -> None:
    household_ticket_details.household_data = {
        "facility_admin_area": {"value": "AF02", "previous_value": "AF01", "approve_status": True}
    }
    household_ticket_details.save()

    service = HouseholdDataUpdateService(household_ticket_details.ticket, {})
    service.close(user)

    household_at_kabul_clinic.refresh_from_db()
    assert household_at_kabul_clinic.facility == kabul_clinic_in_other_area


def test_close_household_update_rejects_admin_area_without_facility(
    household_ticket_details: Any, kabul_clinic: Any, user: User
) -> None:
    household_ticket_details.household_data = {
        "facility_admin_area": {"value": "AF01", "previous_value": None, "approve_status": True}
    }
    household_ticket_details.save()

    service = HouseholdDataUpdateService(household_ticket_details.ticket, {})

    with pytest.raises(ValidationError, match="has no facility to move"):
        service.close(user)


def test_close_household_update_rejects_facility_name_without_a_match(
    household_ticket_details: Any, user: User
) -> None:
    household_ticket_details.household_data = {
        "facility": {"value": "No Such Place", "previous_value": None, "approve_status": True}
    }
    household_ticket_details.save()

    service = HouseholdDataUpdateService(household_ticket_details.ticket, {})

    with pytest.raises(ValidationError, match="does not match exactly one facility"):
        service.close(user)


def test_close_household_update_clears_facility_when_approved_value_is_blank(
    household_at_kabul_clinic: Any, household_ticket_details: Any, user: User
) -> None:
    household_ticket_details.household_data = {
        "facility": {"value": "", "previous_value": "Kabul Clinic", "approve_status": True}
    }
    household_ticket_details.save()

    service = HouseholdDataUpdateService(household_ticket_details.ticket, {})
    service.close(user)

    household_at_kabul_clinic.refresh_from_db()
    assert household_at_kabul_clinic.facility is None


def test_close_household_update_applies_approved_consent_sign(
    household: Any, household_ticket_details: Any, user: User
) -> None:
    household_ticket_details.household_data = {
        "consent_sign": {"value": "consent/signature.jpg", "previous_value": "", "approve_status": True}
    }
    household_ticket_details.save()

    service = HouseholdDataUpdateService(household_ticket_details.ticket, {})
    service.close(user)

    household.refresh_from_db()
    assert household.consent_sign.name == "consent/signature.jpg"


def test_save_currency_change_records_previous_value_as_code(all_currencies: None) -> None:
    usd_currency = Currency.objects.get(code="USD")
    household = HouseholdFactory(create_role=False, currency=usd_currency)
    grievance_ticket = GrievanceTicketFactory(
        category=GrievanceTicket.CATEGORY_DATA_CHANGE,
        issue_type=GrievanceTicket.ISSUE_TYPE_HOUSEHOLD_DATA_CHANGE_DATA_UPDATE,
        business_area=household.business_area,
    )
    extras = {
        "issue_type": {
            "household_data_update_issue_type_extras": {
                "household": household,
                "household_data": {"currency": "EUR"},
            }
        }
    }

    service = HouseholdDataUpdateService(grievance_ticket=grievance_ticket, extras=extras)
    ticket = service.save()[0]

    details = ticket.ticket_details
    assert details.household_data == {
        "currency": {"value": "EUR", "approve_status": False, "previous_value": "USD"},
        "flex_fields": {},
    }


def test_save_currency_change_with_null_previous_currency(all_currencies: None) -> None:
    household = HouseholdFactory(create_role=False, currency=None)
    grievance_ticket = GrievanceTicketFactory(
        category=GrievanceTicket.CATEGORY_DATA_CHANGE,
        issue_type=GrievanceTicket.ISSUE_TYPE_HOUSEHOLD_DATA_CHANGE_DATA_UPDATE,
        business_area=household.business_area,
    )
    extras = {
        "issue_type": {
            "household_data_update_issue_type_extras": {
                "household": household,
                "household_data": {"currency": "USD"},
            }
        }
    }

    service = HouseholdDataUpdateService(grievance_ticket=grievance_ticket, extras=extras)
    ticket = service.save()[0]

    details = ticket.ticket_details
    assert details.household_data == {
        "currency": {"value": "USD", "approve_status": False, "previous_value": None},
        "flex_fields": {},
    }


def test_update_currency_change_records_previous_value_as_code(all_currencies: None) -> None:
    eur_currency = Currency.objects.get(code="EUR")
    household = HouseholdFactory(create_role=False, currency=eur_currency)
    grievance_ticket = GrievanceTicketFactory(
        category=GrievanceTicket.CATEGORY_DATA_CHANGE,
        issue_type=GrievanceTicket.ISSUE_TYPE_HOUSEHOLD_DATA_CHANGE_DATA_UPDATE,
        business_area=household.business_area,
    )
    TicketHouseholdDataUpdateDetailsFactory(
        ticket=grievance_ticket,
        household=household,
        household_data={},
    )
    update_extras = {
        "household_data_update_issue_type_extras": {
            "household": household,
            "household_data": {"currency": "USD"},
        }
    }

    service = HouseholdDataUpdateService(grievance_ticket=grievance_ticket, extras=update_extras)
    ticket = service.update()

    details = ticket.ticket_details
    assert details.household_data == {
        "currency": {"value": "USD", "approve_status": False, "previous_value": "EUR"},
        "flex_fields": {},
    }


def test_close_applies_approved_flex_field_to_household() -> None:
    household = HouseholdFactory(create_role=False, flex_fields={"existing_flex": "keep"})
    ticket_details = TicketHouseholdDataUpdateDetailsFactory(
        household=household,
        household_data={
            "flex_fields": {
                "test_h_f": {"value": "new value", "approve_status": True, "previous_value": None},
            },
        },
    )
    ticket = ticket_details.ticket
    ticket.save()

    service = HouseholdDataUpdateService(ticket, {})
    service.close(UserFactory())
    household.refresh_from_db()

    assert household.flex_fields == {"existing_flex": "keep", "test_h_f": "new value"}


def test_close_applies_flex_field_approved_with_string_status() -> None:
    household = HouseholdFactory(create_role=False, flex_fields={})
    ticket_details = TicketHouseholdDataUpdateDetailsFactory(
        household=household,
        household_data={
            "flex_fields": {
                "test_h_f": {"value": "new value", "approve_status": "true", "previous_value": None},
            },
        },
    )
    ticket = ticket_details.ticket
    ticket.save()

    service = HouseholdDataUpdateService(ticket, {})
    service.close(UserFactory())
    household.refresh_from_db()

    assert household.flex_fields == {"test_h_f": "new value"}


def test_close_skips_unapproved_flex_field() -> None:
    household = HouseholdFactory(create_role=False, flex_fields={})
    ticket_details = TicketHouseholdDataUpdateDetailsFactory(
        household=household,
        household_data={
            "flex_fields": {
                "test_h_f": {"value": "new value", "approve_status": False, "previous_value": None},
            },
        },
    )
    ticket = ticket_details.ticket
    ticket.save()

    service = HouseholdDataUpdateService(ticket, {})
    service.close(UserFactory())
    household.refresh_from_db()

    assert household.flex_fields == {}


def test_close_resolves_currency_from_code(all_currencies) -> None:
    household = HouseholdFactory(create_role=False, currency=None)
    ticket_details = TicketHouseholdDataUpdateDetailsFactory(
        household=household,
        household_data={
            "currency": {"value": "USD", "approve_status": True},
        },
    )
    ticket = ticket_details.ticket
    ticket.save()

    service = HouseholdDataUpdateService(ticket, {})
    service.close(UserFactory())
    household.refresh_from_db()

    usd_currency = Currency.objects.get(code="USD")
    assert household.currency == usd_currency


@pytest.fixture
def deprecated_syp() -> Currency:
    return CurrencyFactory(code="SYP", name="Syrian pound Old", vision_code="SYP", active=False)


@pytest.fixture
def current_syp() -> Currency:
    return CurrencyFactory(code="SYP", name="Syrian pound", vision_code="SYP01", active=True)


@pytest.fixture
def household_without_currency() -> Household:
    return HouseholdFactory(create_role=False, currency=None)


@pytest.fixture
def ticket_setting_currency_to_syp(household_without_currency: Household) -> GrievanceTicket:
    ticket_details = TicketHouseholdDataUpdateDetailsFactory(
        household=household_without_currency,
        household_data={
            "currency": {"value": "SYP", "approve_status": True},
        },
    )
    ticket = ticket_details.ticket
    ticket.save()
    return ticket


def test_close_resolves_active_currency_for_shared_code(
    ticket_setting_currency_to_syp: GrievanceTicket,
    household_without_currency: Household,
    deprecated_syp: Currency,
    current_syp: Currency,
    user: User,
) -> None:
    service = HouseholdDataUpdateService(ticket_setting_currency_to_syp, {})
    service.close(user)
    household_without_currency.refresh_from_db()

    assert household_without_currency.currency == current_syp


@pytest.fixture
def household_on_deprecated_syp(deprecated_syp: Currency) -> Household:
    return HouseholdFactory(create_role=False, currency=deprecated_syp)


@pytest.fixture
def ticket_resubmitting_syp(household_on_deprecated_syp: Household) -> GrievanceTicket:
    ticket_details = TicketHouseholdDataUpdateDetailsFactory(
        household=household_on_deprecated_syp,
        household_data={
            "currency": {"value": "SYP", "approve_status": True},
        },
    )
    ticket = ticket_details.ticket
    ticket.save()
    return ticket


def test_close_moves_household_off_deprecated_currency_for_same_code(
    ticket_resubmitting_syp: GrievanceTicket,
    household_on_deprecated_syp: Household,
    current_syp: Currency,
    user: User,
) -> None:
    service = HouseholdDataUpdateService(ticket_resubmitting_syp, {})
    service.close(user)
    household_on_deprecated_syp.refresh_from_db()

    assert household_on_deprecated_syp.currency == current_syp


@pytest.fixture
def ticket_setting_currency_to_the_syp_alias(household_without_currency: Household) -> GrievanceTicket:
    ticket_details = TicketHouseholdDataUpdateDetailsFactory(
        household=household_without_currency,
        household_data={
            "currency": {"value": "SYP01", "approve_status": True},
        },
    )
    ticket = ticket_details.ticket
    ticket.save()
    return ticket


def test_close_resolves_the_vision_code_alias_to_the_active_row(
    ticket_setting_currency_to_the_syp_alias: GrievanceTicket,
    household_without_currency: Household,
    deprecated_syp: Currency,
    current_syp: Currency,
    user: User,
    django_assert_num_queries,
) -> None:
    service = HouseholdDataUpdateService(ticket_setting_currency_to_the_syp_alias, {})
    with django_assert_num_queries(21):
        service.close(user)
    household_without_currency.refresh_from_db()

    assert household_without_currency.currency == current_syp


@pytest.fixture
def ticket_setting_a_retired_currency(household_on_deprecated_syp: Household) -> GrievanceTicket:
    ticket_details = TicketHouseholdDataUpdateDetailsFactory(
        household=household_on_deprecated_syp,
        household_data={
            "currency": {"value": "VEF", "approve_status": True},
        },
    )
    ticket = ticket_details.ticket
    ticket.save()
    return ticket


def test_close_clears_the_currency_for_a_code_without_an_active_row(
    ticket_setting_a_retired_currency: GrievanceTicket,
    household_on_deprecated_syp: Household,
    currency_retired: Currency,
    user: User,
) -> None:
    # The ticket does not validate FK codes on entry, so close stores NULL for an unresolvable
    # code, as it does for country.
    service = HouseholdDataUpdateService(ticket_setting_a_retired_currency, {})
    service.close(user)
    household_on_deprecated_syp.refresh_from_db()

    assert household_on_deprecated_syp.currency is None


@pytest.fixture
def admin_area_hierarchy(program: Program) -> dict[str, Any]:
    country = CountryFactory()
    program.business_area.countries.add(country)
    area_type_1 = AreaTypeFactory(country=country, area_level=1)
    area_type_2 = AreaTypeFactory(country=country, area_level=2, parent=area_type_1)
    area_type_3 = AreaTypeFactory(country=country, area_level=3, parent=area_type_2)
    area_type_4 = AreaTypeFactory(country=country, area_level=4, parent=area_type_3)
    admin1 = AreaFactory(area_type=area_type_1, p_code="T353366-1")
    admin2 = AreaFactory(area_type=area_type_2, p_code="T353366-2", parent=admin1)
    admin3 = AreaFactory(area_type=area_type_3, p_code="T353366-3", parent=admin2)
    admin4 = AreaFactory(area_type=area_type_4, p_code="T353366-4", parent=admin3)
    new_admin2 = AreaFactory(area_type=area_type_2, p_code="T353366-2N", parent=admin1)
    return {"admin1": admin1, "admin2": admin2, "admin3": admin3, "admin4": admin4, "new_admin2": new_admin2}


@pytest.fixture
def household_with_admin_areas(program: Program, admin_area_hierarchy: dict[str, Any]) -> Household:
    return HouseholdFactory(
        program=program,
        business_area=program.business_area,
        create_role=False,
        admin1=admin_area_hierarchy["admin1"],
        admin2=admin_area_hierarchy["admin2"],
        admin3=admin_area_hierarchy["admin3"],
        admin4=admin_area_hierarchy["admin4"],
    )


@pytest.mark.parametrize("field_name", ["admin1", "admin2", "admin3", "admin4"])
def test_save_admin_level_records_previous_p_code(
    household_with_admin_areas: Household, data_change_ticket: Any, field_name: str
) -> None:
    service = HouseholdDataUpdateService(
        grievance_ticket=data_change_ticket,
        extras={
            "issue_type": {
                "household_data_update_issue_type_extras": {
                    "household": household_with_admin_areas,
                    "household_data": {field_name: "T353366-2N"},
                }
            }
        },
    )

    ticket = service.save()[0]

    assert ticket.ticket_details.household_data[field_name] == {
        "value": "T353366-2N",
        "approve_status": False,
        "previous_value": getattr(household_with_admin_areas, field_name).p_code,
    }


def test_close_household_update_applies_admin_level_change(
    household_with_admin_areas: Household, admin_area_hierarchy: dict[str, Any], user: User, data_change_ticket: Any
) -> None:
    TicketHouseholdDataUpdateDetailsFactory(
        ticket=data_change_ticket,
        household=household_with_admin_areas,
        household_data={
            "admin2": {"value": "T353366-2N", "approve_status": True},
            "admin4": {"value": "T353366-4", "approve_status": False},
        },
    )

    HouseholdDataUpdateService(data_change_ticket, {}).close(user)

    household_with_admin_areas.refresh_from_db()
    assert household_with_admin_areas.admin1 == admin_area_hierarchy["admin1"]
    assert household_with_admin_areas.admin2 == admin_area_hierarchy["new_admin2"]
    assert household_with_admin_areas.admin3 is None
    assert household_with_admin_areas.admin4 is None


def test_apply_admin_area_changes_rejects_unknown_area_code(
    household_with_admin_areas: Household,
) -> None:
    with pytest.raises(ValidationError, match="Invalid admin2 area for this business area: UNKNOWN"):
        apply_admin_area_changes(household_with_admin_areas, {"admin2": "UNKNOWN"})


def test_apply_admin_area_changes_rejects_areas_from_different_hierarchies(
    household_with_admin_areas: Household, admin_area_hierarchy: dict[str, Any]
) -> None:
    other_admin1 = AreaFactory(area_type=admin_area_hierarchy["admin1"].area_type, p_code="T353366-1B")
    other_admin2 = AreaFactory(
        area_type=admin_area_hierarchy["admin2"].area_type,
        p_code="T353366-2B",
        parent=other_admin1,
    )

    with pytest.raises(ValidationError, match="Selected administrative areas must belong to the same hierarchy"):
        apply_admin_area_changes(
            household_with_admin_areas,
            {"admin1": admin_area_hierarchy["admin1"].p_code, "admin2": other_admin2.p_code},
        )


def test_apply_admin_area_changes_rejects_missing_ancestor_level(
    household_with_admin_areas: Household, admin_area_hierarchy: dict[str, Any]
) -> None:
    detached_admin2 = AreaFactory(
        area_type=admin_area_hierarchy["admin2"].area_type,
        p_code="T353366-2D",
    )

    with pytest.raises(ValidationError, match="Selected administrative areas must belong to the same hierarchy"):
        apply_admin_area_changes(
            household_with_admin_areas,
            {"admin1": admin_area_hierarchy["admin1"].p_code, "admin2": detached_admin2.p_code},
        )


@pytest.fixture
def household_with_zip_code(program: Program) -> Household:
    return HouseholdFactory(
        program=program,
        business_area=program.business_area,
        create_role=False,
        zip_code="OLD123",
    )


@pytest.fixture
def approved_household_zip_code_ticket(
    data_change_ticket: GrievanceTicket, household_with_zip_code: Household
) -> GrievanceTicket:
    TicketHouseholdDataUpdateDetailsFactory(
        ticket=data_change_ticket,
        household=household_with_zip_code,
        household_data={"zip_code": {"value": "NEW456", "approve_status": True}},
    )
    return data_change_ticket


def test_save_household_zip_code_records_previous_value(
    household_with_zip_code: Household, data_change_ticket: GrievanceTicket
) -> None:
    service = HouseholdDataUpdateService(
        data_change_ticket,
        {
            "issue_type": {
                "household_data_update_issue_type_extras": {
                    "household": household_with_zip_code,
                    "household_data": {"zip_code": "NEW456"},
                }
            }
        },
    )

    ticket = service.save()[0]

    assert ticket.ticket_details.household_data["zip_code"] == {
        "value": "NEW456",
        "approve_status": False,
        "previous_value": "OLD123",
    }


def test_close_household_update_applies_zip_code(
    approved_household_zip_code_ticket: GrievanceTicket, household_with_zip_code: Household, user: User
) -> None:
    HouseholdDataUpdateService(approved_household_zip_code_ticket, {}).close(user)

    household_with_zip_code.refresh_from_db()
    assert household_with_zip_code.zip_code == "NEW456"
