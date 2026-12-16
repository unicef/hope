"""Tests for program utility functions."""

import hashlib
import json
from typing import Any
from unittest.mock import patch

from constance.test import override_config
from django.core.cache import cache
from django.db.utils import IntegrityError
import pytest

from extras.test_utils.factories import (
    BusinessAreaFactory,
    DocumentFactory,
    HouseholdFactory,
    IndividualFactory,
    IndividualIdentityFactory,
    IndividualRoleInHouseholdFactory,
    ProgramFactory,
    RegistrationDataImportFactory,
    UserFactory,
)
from hope.apps.household.celery_tasks import enroll_households_to_program_async_task
from hope.apps.household.const import (
    ROLE_ALTERNATE,
    ROLE_PRIMARY,
)
from hope.apps.program.utils import (
    CopyProgramPopulation,
    _create_enrollment_rdi,
    _format_integrity_error,
    _prepare_and_save_household_copy,
    copy_program_object,
    enroll_households_to_program,
    generate_rdi_unique_name,
)
from hope.models import (
    BusinessArea,
    Currency,
    Document,
    Household,
    Individual,
    IndividualIdentity,
    IndividualRoleInHousehold,
    Program,
    RegistrationDataImport,
    User,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def afghanistan(db: Any) -> BusinessArea:
    return BusinessAreaFactory(name="Afghanistan", slug="afghanistan")


@pytest.fixture
def ukraine(db: Any) -> BusinessArea:
    return BusinessAreaFactory(
        name="Ukraine", slug="ukraine", ingest_source=BusinessArea.IngestSource.COUNTRY_WORKSPACE_ONLY
    )


@pytest.fixture
def user(db: Any) -> User:
    return UserFactory()


@pytest.fixture
def program1(afghanistan: BusinessArea) -> Program:
    return ProgramFactory(name="Program 1", business_area=afghanistan)


@pytest.fixture
def program2(afghanistan: BusinessArea) -> Program:
    return ProgramFactory(name="Program 2", business_area=afghanistan)


@pytest.fixture
def household_original_already_enrolled(program1: Program) -> Household:
    return HouseholdFactory(
        program=program1,
        head_of_household=IndividualFactory(household=None, program=program1),
    )


@pytest.fixture
def household_already_enrolled(
    program2: Program,
    household_original_already_enrolled: Household,
) -> Household:
    individual_already_enrolled = IndividualFactory(household=None, program=program2)
    household = HouseholdFactory(
        program=program2,
        head_of_household=individual_already_enrolled,
        copied_from=household_original_already_enrolled,
        unicef_id=household_original_already_enrolled.unicef_id,
    )
    individual_already_enrolled.household = household
    individual_already_enrolled.save()
    return household


@pytest.fixture
def individual_hoh(program1: Program) -> Individual:
    return IndividualFactory(household=None, program=program1)


@pytest.fixture
def individual1(program1: Program) -> Individual:
    ind = IndividualFactory(household=None, program=program1)
    DocumentFactory(individual=ind)
    IndividualIdentityFactory(individual=ind)
    return ind


@pytest.fixture
def individual_2_original(program1: Program) -> Individual:
    return IndividualFactory(household=None, program=program1)


@pytest.fixture
def individual_2_already_enrolled(program2: Program, individual_2_original: Individual) -> Individual:
    individual = IndividualFactory(household=None, program=program2)
    individual.copied_from = individual_2_original
    individual.unicef_id = individual_2_original.unicef_id
    individual.save()
    DocumentFactory(individual=individual)
    IndividualIdentityFactory(individual=individual)
    return individual


@pytest.fixture
def household(
    program1: Program,
    individual_hoh: Individual,
    individual1: Individual,
    individual_2_original: Individual,
) -> Household:
    household = HouseholdFactory(
        program=program1,
        head_of_household=individual_hoh,
    )
    household.refresh_from_db()
    household.individuals.set([individual1, individual_2_original])

    individual_hoh.household = household
    individual_hoh.save()

    IndividualRoleInHouseholdFactory(
        individual=individual_2_original,
        household=household,
        role=ROLE_ALTERNATE,
    )
    primary_role = IndividualRoleInHousehold.objects.get(
        household=household,
        role=ROLE_PRIMARY,
    )
    primary_role.individual = individual1
    primary_role.save()

    return household


@pytest.fixture
def individual_hoh_e(program1: Program) -> Individual:
    return IndividualFactory(household=None, program=program1)


@pytest.fixture
def household_external(program1: Program, individual_hoh_e: Individual) -> Household:
    household = HouseholdFactory(
        program=program1,
        head_of_household=individual_hoh_e,
    )
    individual_hoh_e.household = household
    individual_hoh_e.save()
    return household


@pytest.fixture
def individual_external(program1: Program, household_external: Household) -> Individual:
    ind = IndividualFactory(household=None, program=program1)
    primary_role = IndividualRoleInHousehold.objects.get(
        household=household_external,
        role=ROLE_PRIMARY,
    )
    primary_role.individual = ind
    primary_role.save()
    return ind


@pytest.fixture
def enrollment_test_data(
    user: User,
    program1: Program,
    program2: Program,
    household_original_already_enrolled: Household,
    household_already_enrolled: Household,
    household: Household,
    individual1: Individual,
    individual_2_original: Individual,
    individual_2_already_enrolled: Individual,
    individual_hoh: Individual,
    household_external: Household,
    individual_external: Individual,
    individual_hoh_e: Individual,
) -> dict:
    return {
        "user": user,
        "program1": program1,
        "program2": program2,
        "household_original_already_enrolled": household_original_already_enrolled,
        "household_already_enrolled": household_already_enrolled,
        "household": household,
        "individual1": individual1,
        "individual_2_original": individual_2_original,
        "individual_2_already_enrolled": individual_2_already_enrolled,
        "individual_hoh": individual_hoh,
        "household_external": household_external,
        "individual_external": individual_external,
        "individual_hoh_e": individual_hoh_e,
    }


@pytest.fixture
def source_individual(afghanistan: BusinessArea, program1: Program) -> Individual:
    return IndividualFactory(
        household=None,
        business_area=afghanistan,
        program=program1,
        country_workspace_id="CW-IND-1",
        originating_id="API#IND-1",
    )


@pytest.fixture
def source_household(afghanistan: BusinessArea, program1: Program, source_individual: Individual) -> Household:
    return HouseholdFactory(
        business_area=afghanistan,
        program=program1,
        head_of_household=source_individual,
        originating_id="API#HH-1",
    )


@pytest.fixture
def source_household_with_linked_head(
    afghanistan: BusinessArea, program1: Program, source_individual: Individual
) -> Household:
    household = HouseholdFactory(
        business_area=afghanistan,
        program=program1,
        head_of_household=source_individual,
        originating_id="API#HH-1",
    )
    source_individual.household = household
    source_individual.save()
    return household


@pytest.fixture
def country_workspace_id_only_individual(afghanistan: BusinessArea, program1: Program) -> Individual:
    return IndividualFactory(
        household=None,
        business_area=afghanistan,
        program=program1,
        country_workspace_id="CW-IND-2",
        originating_id=None,
    )


@pytest.fixture
def country_workspace_id_only_household(
    afghanistan: BusinessArea, program1: Program, country_workspace_id_only_individual: Individual
) -> Household:
    return HouseholdFactory(
        business_area=afghanistan,
        program=program1,
        head_of_household=country_workspace_id_only_individual,
        originating_id=None,
    )


@pytest.fixture
def originating_id_only_individual(afghanistan: BusinessArea, program1: Program) -> Individual:
    return IndividualFactory(
        household=None,
        business_area=afghanistan,
        program=program1,
        country_workspace_id=None,
        originating_id="API#IND-3",
    )


@pytest.fixture
def originating_id_only_household(
    afghanistan: BusinessArea, program1: Program, originating_id_only_individual: Individual
) -> Household:
    return HouseholdFactory(
        business_area=afghanistan,
        program=program1,
        head_of_household=originating_id_only_individual,
        originating_id="API#HH-3",
    )


@pytest.mark.usefixtures("mock_elasticsearch")
def test_enroll_household_to_program_already_enrolled(enrollment_test_data: dict) -> None:
    hh_count = Household.objects.count()
    ind_count = Individual.objects.count()

    enroll_households_to_program(
        Household.objects.filter(id=enrollment_test_data["household_already_enrolled"].id),
        enrollment_test_data["program2"],
        str(enrollment_test_data["user"].pk),
    )
    assert hh_count == Household.objects.count()
    assert ind_count == Individual.objects.count()


@pytest.mark.usefixtures("mock_elasticsearch")
def test_enroll_original_household_to_program_representation_already_enrolled(enrollment_test_data: dict) -> None:
    hh_count = Household.objects.count()
    ind_count = Individual.objects.count()

    enroll_households_to_program(
        Household.objects.filter(id=enrollment_test_data["household_original_already_enrolled"].id),
        enrollment_test_data["program2"],
        str(enrollment_test_data["user"].pk),
    )
    assert hh_count == Household.objects.count()
    assert ind_count == Individual.objects.count()


@pytest.mark.usefixtures("mock_elasticsearch")
def test_enroll_household_to_program(enrollment_test_data: dict) -> None:
    hh_count = Household.objects.count()
    ind_count = Individual.objects.count()
    document_count = Document.objects.count()
    identities_count = IndividualIdentity.objects.count()
    roles_count = IndividualRoleInHousehold.objects.count()
    original_household_id = enrollment_test_data["household"].id

    enroll_households_to_program(
        Household.objects.filter(id=enrollment_test_data["household"].id),
        enrollment_test_data["program2"],
        str(enrollment_test_data["user"].pk),
    )

    enrollment_test_data["individual_2_already_enrolled"].refresh_from_db()
    # 1 new hh enrolled to program2
    assert hh_count + 1 == Household.objects.count()
    # 2 new individuals enrolled to program2, individual1 and individual_hoh, individual2 was already in program 2
    assert ind_count + 2 == Individual.objects.count()
    # 1 new object related to individual1 enrolled to program2
    assert document_count + 1 == Document.objects.count()
    assert identities_count + 1 == IndividualIdentity.objects.count()
    assert roles_count + 2 == IndividualRoleInHousehold.objects.count()

    original_household = Household.objects.get(id=original_household_id)
    enrolled_household = original_household.copied_to.first()

    assert enrollment_test_data["individual_2_already_enrolled"].household == enrolled_household
    assert original_household.copied_to.count() == 1
    assert enrolled_household.program == enrollment_test_data["program2"]
    assert enrolled_household.unicef_id == original_household.unicef_id
    assert (
        enrolled_household.head_of_household
        == enrollment_test_data["individual_hoh"].copied_to.filter(program=enrollment_test_data["program2"]).first()
    )
    assert enrolled_household.individuals.count() == original_household.individuals.count() == 3
    assert enrolled_household.individuals.first().program == enrollment_test_data["program2"]

    assert IndividualRoleInHousehold.objects.filter(
        individual=enrollment_test_data["individual1"]
        .copied_to.filter(program=enrollment_test_data["program2"])
        .first(),
        household=enrolled_household,
        role=ROLE_PRIMARY,
    ).first()
    assert IndividualRoleInHousehold.objects.filter(
        individual=enrollment_test_data["individual_2_original"]
        .copied_to.filter(program=enrollment_test_data["program2"])
        .first(),
        household=enrolled_household,
        role=ROLE_ALTERNATE,
    ).first()


@pytest.mark.usefixtures("mock_elasticsearch")
def test_enroll_household_with_external_collector(enrollment_test_data: dict) -> None:
    hh_count = Household.objects.count()
    ind_count = Individual.objects.count()
    roles_count = IndividualRoleInHousehold.objects.count()

    enroll_households_to_program(
        Household.objects.filter(id=enrollment_test_data["household_external"].id),
        enrollment_test_data["program2"],
        str(enrollment_test_data["user"].pk),
    )
    hh = Household.objects.order_by("created_at").last()
    assert hh_count + 1 == Household.objects.count()
    # 2 new individuals enrolled - individual_external and individual_hoh
    assert ind_count + 2 == Individual.objects.count()
    assert roles_count + 1 == IndividualRoleInHousehold.objects.count()

    assert (
        hh.head_of_household
        == enrollment_test_data["individual_hoh_e"].copied_to.filter(program=enrollment_test_data["program2"]).first()
    )
    assert (
        enrollment_test_data["individual_external"].copied_to.filter(program=enrollment_test_data["program2"]).first()
        is not None
    )
    assert (
        IndividualRoleInHousehold.objects.filter(
            individual=enrollment_test_data["individual_external"]
            .copied_to.filter(program=enrollment_test_data["program2"])
            .first(),
            household=hh,
            role=ROLE_PRIMARY,
        ).first()
        is not None
    )


@pytest.mark.usefixtures("mock_elasticsearch")
def test_enroll_household_with_head_of_household_already_copied(enrollment_test_data: dict) -> None:
    head_of_household_already_enrolled_program1 = IndividualFactory(
        household=None, program=enrollment_test_data["program1"]
    )
    head_of_household_already_enrolled_program1.refresh_from_db()

    head_of_household_already_enrolled_program2 = IndividualFactory(
        household=None,
        program=enrollment_test_data["program2"],
        unicef_id=head_of_household_already_enrolled_program1.unicef_id,
    )

    household_already_with_head_already_enrolled = HouseholdFactory(
        program=enrollment_test_data["program1"],
        head_of_household=head_of_household_already_enrolled_program1,
        copied_from=None,
    )
    head_of_household_already_enrolled_program1.household = household_already_with_head_already_enrolled
    head_of_household_already_enrolled_program1.save()
    hh_count = Household.objects.count()
    ind_count = Individual.objects.count()

    enroll_households_to_program(
        Household.objects.filter(id=household_already_with_head_already_enrolled.id),
        enrollment_test_data["program2"],
        str(enrollment_test_data["user"].pk),
    )
    hh = Household.objects.order_by("created_at").last()
    assert hh_count + 1 == Household.objects.count()
    assert ind_count == Individual.objects.count()

    assert hh.head_of_household == head_of_household_already_enrolled_program2
    assert hh.program == enrollment_test_data["program2"]


@pytest.mark.elasticsearch
@pytest.mark.usefixtures("django_elasticsearch_setup")
@pytest.mark.xdist_group(name="elasticsearch")
@override_config(IS_ELASTICSEARCH_ENABLED=True)
def test_enroll_households_to_program_task(enrollment_test_data: dict, django_capture_on_commit_callbacks: Any) -> None:
    hh_count = Household.objects.count()
    ind_count = Individual.objects.count()
    with django_capture_on_commit_callbacks(execute=True):
        enroll_households_to_program_async_task(
            [enrollment_test_data["household_already_enrolled"].id],
            str(enrollment_test_data["program2"].pk),
            str(enrollment_test_data["user"].pk),
        )
    assert hh_count == Household.objects.count()
    assert ind_count == Individual.objects.count()


@pytest.mark.elasticsearch
@pytest.mark.usefixtures("django_elasticsearch_setup")
@pytest.mark.xdist_group(name="elasticsearch")
@override_config(IS_ELASTICSEARCH_ENABLED=True)
def test_enroll_households_to_program_task_already_running(
    enrollment_test_data: dict, django_capture_on_commit_callbacks: Any
) -> None:
    hh_count = Household.objects.count()
    ind_count = Individual.objects.count()

    task_params = {
        "task_name": "enroll_households_to_program_async_task",
        "household_ids": [str(enrollment_test_data["household"].id)],
        "program_for_enroll_id": str(enrollment_test_data["program2"].pk),
    }
    task_params_str = json.dumps(task_params, sort_keys=True)
    cache_key = "enroll_households_to_program_async_task_" + hashlib.sha256(task_params_str.encode()).hexdigest()
    cache.set(cache_key, True, timeout=24 * 60 * 60)

    with django_capture_on_commit_callbacks(execute=True):
        enroll_households_to_program_async_task(
            [enrollment_test_data["household"].id],
            str(enrollment_test_data["program2"].pk),
            str(enrollment_test_data["user"].pk),
        )

    assert hh_count == Household.objects.count()
    assert ind_count == Individual.objects.count()

    cache.delete(cache_key)

    with django_capture_on_commit_callbacks(execute=True):
        enroll_households_to_program_async_task(
            [enrollment_test_data["household"].id],
            str(enrollment_test_data["program2"].pk),
            str(enrollment_test_data["user"].pk),
        )

    assert hh_count + 1 == Household.objects.count()
    assert ind_count + 2 == Individual.objects.count()


@patch("hope.apps.program.utils.randbelow")
def test_generate_rdi_unique_name_when_conflicts(mock_randbelow: Any, program1: Program) -> None:
    mock_randbelow.side_effect = [1111, 5555]
    RegistrationDataImportFactory(
        business_area=program1.business_area,
        name="RDI for enroll households to Programme: Program 1",
    )
    result = generate_rdi_unique_name(program1)
    expected_name = "RDI for enroll households to Programme: Program 1 (2111)"
    assert result == expected_name


@patch("hope.apps.program.utils.randbelow")
def test_generate_rdi_unique_name_no_conflicts(mock_randbelow: Any, program1: Program) -> None:
    mock_randbelow.return_value = 3333
    result = generate_rdi_unique_name(program1)
    expected_name = "RDI for enroll households to Programme: Program 1"
    assert result == expected_name
    assert not RegistrationDataImport.objects.filter(name=expected_name).exists()


@pytest.mark.parametrize(
    ("household_unicef_id", "error_message", "expected_substring"),
    [
        (
            "HH-001",
            (
                'duplicate key value violates unique constraint "unique_if_not_removed_and_valid_for_representations"'
                " DETAIL: Key (document_number, country_id)=(123, AF) already exists."
            ),
            "Document already exists: 123",
        ),
        (
            "HH-002",
            "some error message DETAIL: more info here",
            "some error message",
        ),
        (
            "HH-003",
            "simple error without detail keyword",
            "simple error without detail keyword",
        ),
        (
            "HH-004",
            (
                'duplicate key value violates unique constraint "unique_if_not_removed_and_valid_for_representations"'
                " but no key-value pairs here"
            ),
            'unique_if_not_removed_and_valid_for_representations" but no key-value pairs here',
        ),
    ],
)
def test_format_integrity_error(household_unicef_id: str, error_message: str, expected_substring: str) -> None:
    error = IntegrityError(error_message)
    result = _format_integrity_error(household_unicef_id, error)
    assert result.startswith(f"{household_unicef_id}: ")
    assert expected_substring in result


def test_create_enrollment_rdi_returns_merged_rdi(program1: Program, user: User) -> None:
    rdi = _create_enrollment_rdi(program1, str(user.pk))
    assert rdi.status == RegistrationDataImport.MERGED
    assert rdi.data_source == RegistrationDataImport.ENROLL_FROM_PROGRAM
    assert rdi.program == program1
    assert rdi.business_area == program1.business_area


@pytest.mark.usefixtures("mock_elasticsearch")
def test_prepare_and_save_household_copy_head_in_individuals_dict(
    program2: Program, household: Household, individual_hoh: Individual
) -> None:
    rdi = RegistrationDataImportFactory(business_area=program2.business_area, program=program2)
    new_individual = IndividualFactory(household=None, program=program2)
    individuals_dict = {individual_hoh.unicef_id: new_individual}

    original_id = household.id
    _prepare_and_save_household_copy(household, program2, rdi, individuals_dict, {})

    assert household.pk != original_id
    assert household.copied_from_id == original_id
    assert household.program == program2
    assert household.head_of_household == new_individual
    assert household.total_cash_received is None


@pytest.mark.usefixtures("mock_elasticsearch")
def test_prepare_and_save_household_copy_head_in_exclude_dict(
    program2: Program, household: Household, individual_hoh: Individual
) -> None:
    rdi = RegistrationDataImportFactory(business_area=program2.business_area, program=program2)
    target_individual = IndividualFactory(household=None, program=program2)
    individuals_to_exclude_dict = {str(individual_hoh.unicef_id): target_individual.id}

    original_id = household.id
    _prepare_and_save_household_copy(household, program2, rdi, {}, individuals_to_exclude_dict)

    assert household.pk != original_id
    assert household.copied_from_id == original_id
    assert household.head_of_household_id == target_individual.id


@pytest.mark.usefixtures("mock_elasticsearch")
def test_copy_program_population_creates_collections_when_missing(
    program1: Program, program2: Program, user: User
) -> None:
    individual_hoh = IndividualFactory(household=None, program=program1)
    hh = HouseholdFactory(program=program1, head_of_household=individual_hoh)
    individual_hoh.refresh_from_db()

    assert individual_hoh.individual_collection is None
    assert hh.household_collection is None

    rdi = RegistrationDataImportFactory(business_area=program2.business_area, program=program2)

    copier = CopyProgramPopulation(
        copy_from_individuals=Individual.objects.filter(pk=individual_hoh.pk),
        copy_from_households=Household.objects.filter(pk=hh.pk),
        program=program2,
        rdi=rdi,
        create_collection=True,
    )
    copier.copy_program_population()

    individual_hoh.refresh_from_db()
    hh.refresh_from_db()

    assert individual_hoh.individual_collection is not None
    assert hh.household_collection is not None

    copied_individual = Individual.objects.filter(program=program2, copied_from=individual_hoh).first()
    assert copied_individual is not None
    assert copied_individual.individual_collection == individual_hoh.individual_collection


@pytest.fixture
def household_on_deprecated_syp(program1: Program, currency_syp_deprecated: Currency) -> Household:
    return HouseholdFactory(
        program=program1,
        head_of_household=IndividualFactory(household=None, program=program1),
        currency=currency_syp_deprecated,
    )


@pytest.fixture
def program2_rdi(program2: Program) -> RegistrationDataImport:
    return RegistrationDataImportFactory(business_area=program2.business_area, program=program2)


@pytest.mark.usefixtures("mock_elasticsearch", "currency_syp")
def test_copy_program_population_keeps_the_currency_row_of_the_copied_household(
    program2: Program,
    program2_rdi: RegistrationDataImport,
    household_on_deprecated_syp: Household,
    currency_syp_deprecated: Currency,
    django_assert_num_queries,
) -> None:
    # A copy between programmes carries the FK over, never the code, so it cannot land on the
    # active row that shares the deprecated one's code.
    copier = CopyProgramPopulation(
        copy_from_individuals=Individual.objects.filter(pk=household_on_deprecated_syp.head_of_household_id),
        copy_from_households=Household.objects.filter(pk=household_on_deprecated_syp.pk),
        program=program2,
        rdi=program2_rdi,
    )

    with django_assert_num_queries(31):
        copier.copy_program_population()

    copied_household = Household.objects.get(program=program2, copied_from=household_on_deprecated_syp)
    assert copied_household.currency == currency_syp_deprecated


@pytest.mark.usefixtures("mock_elasticsearch")
def test_enroll_households_raises_on_integrity_error(enrollment_test_data: dict) -> None:
    with patch(
        "hope.apps.program.utils._prepare_and_save_household_copy",
        side_effect=IntegrityError("duplicate key"),
    ):
        with pytest.raises(Exception, match="Following households failed"):
            enroll_households_to_program(
                Household.objects.filter(id=enrollment_test_data["household"].id),
                enrollment_test_data["program2"],
                str(enrollment_test_data["user"].pk),
            )


@pytest.mark.usefixtures("mock_elasticsearch")
def test_copy_program_population_clears_country_workspace_id_and_originating_id(
    afghanistan: BusinessArea, program2: Program, source_individual: Individual, source_household: Household
) -> None:
    rdi = RegistrationDataImportFactory(business_area=afghanistan, program=program2)

    CopyProgramPopulation(
        copy_from_individuals=Individual.objects.filter(pk=source_individual.pk),
        copy_from_households=Household.objects.filter(pk=source_household.pk),
        program=program2,
        rdi=rdi,
        create_collection=False,
    ).copy_program_population()

    copied_individual = Individual.objects.get(program=program2, copied_from=source_individual)
    copied_household = Household.objects.get(program=program2, copied_from=source_household)
    source_individual.refresh_from_db()
    source_household.refresh_from_db()
    assert copied_individual.country_workspace_id is None
    assert copied_individual.originating_id is None
    assert copied_household.originating_id is None
    assert source_individual.country_workspace_id == "CW-IND-1"
    assert source_individual.originating_id == "API#IND-1"
    assert source_household.originating_id == "API#HH-1"


@pytest.mark.usefixtures("mock_elasticsearch")
def test_copy_program_population_does_not_violate_country_workspace_id_constraint(
    afghanistan: BusinessArea,
    program2: Program,
    country_workspace_id_only_individual: Individual,
    country_workspace_id_only_household: Household,
) -> None:
    CopyProgramPopulation(
        copy_from_individuals=Individual.objects.filter(pk=country_workspace_id_only_individual.pk),
        copy_from_households=Household.objects.filter(pk=country_workspace_id_only_household.pk),
        program=program2,
        rdi=RegistrationDataImportFactory(business_area=afghanistan, program=program2),
        create_collection=False,
    ).copy_program_population()

    assert Individual.objects.filter(copied_from=country_workspace_id_only_individual).count() == 1
    assert Household.objects.filter(copied_from=country_workspace_id_only_household).count() == 1


@pytest.mark.usefixtures("mock_elasticsearch")
def test_copy_program_population_does_not_violate_originating_id_constraint(
    afghanistan: BusinessArea,
    program2: Program,
    originating_id_only_individual: Individual,
    originating_id_only_household: Household,
) -> None:
    CopyProgramPopulation(
        copy_from_individuals=Individual.objects.filter(pk=originating_id_only_individual.pk),
        copy_from_households=Household.objects.filter(pk=originating_id_only_household.pk),
        program=program2,
        rdi=RegistrationDataImportFactory(business_area=afghanistan, program=program2),
        create_collection=False,
    ).copy_program_population()

    assert Individual.objects.filter(copied_from=originating_id_only_individual).count() == 1
    assert Household.objects.filter(copied_from=originating_id_only_household).count() == 1


@pytest.mark.usefixtures("mock_elasticsearch")
def test_enroll_households_to_program_clears_country_workspace_id_and_originating_id(
    program2: Program,
    user: User,
    source_individual: Individual,
    source_household_with_linked_head: Household,
) -> None:
    enroll_households_to_program(
        Household.objects.filter(pk=source_household_with_linked_head.pk),
        program2,
        str(user.pk),
    )

    copied_individual = Individual.objects.get(program=program2, copied_from=source_individual)
    copied_household = Household.objects.get(program=program2, copied_from=source_household_with_linked_head)
    assert copied_individual.country_workspace_id is None
    assert copied_individual.originating_id is None
    assert copied_household.originating_id is None


@pytest.mark.usefixtures("mock_elasticsearch")
def test_copy_roles_per_household_raises_when_individual_missing_in_target_program(
    program1: Program, program2: Program
) -> None:
    hoh = IndividualFactory(household=None, program=program1)
    household = HouseholdFactory(program=program1, head_of_household=hoh)
    external = IndividualFactory(household=None, program=program1)
    IndividualRoleInHouseholdFactory(household=household, individual=external, role=ROLE_ALTERNATE)

    target_hh = HouseholdFactory(
        program=program2,
        head_of_household=IndividualFactory(household=None, program=program2),
        copied_from=household,
    )

    copier = CopyProgramPopulation(
        copy_from_individuals=Individual.objects.filter(pk=hoh.pk),
        copy_from_households=Household.objects.filter(pk=household.pk),
        program=program2,
        rdi=RegistrationDataImportFactory(business_area=program2.business_area, program=program2),
        create_collection=False,
    )

    with pytest.raises(ValueError, match="Cannot copy role"):
        copier.copy_roles_per_household(target_hh)


def test_copy_program_object_disables_biometric_deduplication(ukraine: BusinessArea, user: User) -> None:
    program = ProgramFactory(
        name="Program with biometric deduplication",
        business_area=ukraine,
        biometric_deduplication_enabled=True,
    )

    copied_program = copy_program_object(str(program.id), {"name": "Program copy", "code": "CPY1"}, user)

    assert copied_program.biometric_deduplication_enabled is False
    program.refresh_from_db()
    assert program.biometric_deduplication_enabled is True
