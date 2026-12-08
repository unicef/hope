from decimal import Decimal
import uuid

import pytest

from extras.test_utils.factories import (
    BiometricDeduplicationEngineSimilarityPairFactory,
    BusinessAreaFactory,
    IndividualFactory,
    ProgramFactory,
    RegistrationDataImportFactory,
    UserFactory,
)
from hope.apps.grievance.models import GrievanceTicket
from hope.apps.registration_data.api.deduplication_engine import (
    SimilarityPair,
)
from hope.apps.registration_data.services.deduplication_engine import DeduplicationEngineService
from hope.models import BiometricDedupeSimilarityPair, BusinessArea, RegistrationDataImport

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def mock_deduplication_engine_env_vars(settings) -> None:
    settings.DEDUPLICATION_ENGINE_API_KEY = "TEST"
    settings.DEDUPLICATION_ENGINE_API_URL = "TEST"


@pytest.fixture
def biometric_deduplication_context() -> dict[str, object]:
    business_area = BusinessAreaFactory(
        slug="afghanistan", name="Afghanistan", ingest_source=BusinessArea.IngestSource.COUNTRY_WORKSPACE_ONLY
    )
    user = UserFactory()
    program = ProgramFactory(
        business_area=business_area,
        biometric_deduplication_enabled=True,
    )
    return {
        "business_area": business_area,
        "user": user,
        "program": program,
    }


def test_store_results(biometric_deduplication_context: dict[str, object]) -> None:
    program = biometric_deduplication_context["program"]
    individuals = IndividualFactory.create_batch(3, program=program, business_area=program.business_area)
    ind1, ind2, ind3 = sorted(individuals, key=lambda x: x.id)

    service = DeduplicationEngineService()
    similarity_pairs = [
        SimilarityPair(score=0.5, first=str(ind2.id), second=str(ind1.id), status_code="200"),
        SimilarityPair(score=0.5, first=str(ind1.id), second=str(ind2.id), status_code="200"),
        SimilarityPair(score=0.7, first=str(ind1.id), second=str(ind3.id), status_code="200"),
        SimilarityPair(score=0.8, first=str(ind3.id), second=str(ind2.id), status_code="200"),
        SimilarityPair(score=0.9, first=str(ind3.id), second=str(ind3.id), status_code="200"),
    ]

    service.store_biometric_similarity_pairs(program, similarity_pairs)

    assert program.deduplication_engine_similarity_pairs.count() == 3
    assert program.deduplication_engine_similarity_pairs.filter(
        individual1=ind1, individual2=ind2, similarity_score=50.00
    ).exists()
    assert program.deduplication_engine_similarity_pairs.filter(
        individual1=ind1, individual2=ind3, similarity_score=70.00
    ).exists()
    assert program.deduplication_engine_similarity_pairs.filter(
        individual1=ind2, individual2=ind3, similarity_score=80.00
    ).exists()


def test_store_results_no_individuals(biometric_deduplication_context: dict[str, object]) -> None:
    program = biometric_deduplication_context["program"]
    service = DeduplicationEngineService()
    similarity_pairs = [
        SimilarityPair(score=0.0, status_code="404"),
    ]

    service.store_biometric_similarity_pairs(program, similarity_pairs)
    assert program.deduplication_engine_similarity_pairs.count() == 0


def test_store_results_1_individual(biometric_deduplication_context: dict[str, object]) -> None:
    program = biometric_deduplication_context["program"]
    ind1 = IndividualFactory.create_batch(1, program=program, business_area=program.business_area)[0]
    service = DeduplicationEngineService()
    similarity_pairs = [
        SimilarityPair(score=0.0, first=str(ind1.id), status_code="429"),
    ]

    service.store_biometric_similarity_pairs(program, similarity_pairs)

    assert program.deduplication_engine_similarity_pairs.count() == 1
    assert program.deduplication_engine_similarity_pairs.filter(
        individual1=ind1, individual2=None, similarity_score=0.00
    ).exists()


def test_store_results_not_existing_individual(biometric_deduplication_context: dict[str, object]) -> None:
    program = biometric_deduplication_context["program"]
    ind1 = IndividualFactory.create_batch(1, program=program, business_area=program.business_area)[0]
    service = DeduplicationEngineService()
    similarity_pairs = [
        SimilarityPair(score=70.0, first=str(ind1.id), second=str(uuid.uuid4()), status_code="429"),
    ]

    service.store_biometric_similarity_pairs(program, similarity_pairs)

    assert program.deduplication_engine_similarity_pairs.count() == 0


def test_bulk_add_pairs_country_workspace_id_translates_cw_ids_to_uuids(
    biometric_deduplication_context: dict[str, object],
) -> None:
    program = biometric_deduplication_context["program"]
    ind1 = IndividualFactory(program=program, business_area=program.business_area, country_workspace_id="CW-001")
    ind2 = IndividualFactory(program=program, business_area=program.business_area, country_workspace_id="CW-002")
    similarity_pairs = [
        SimilarityPair(score=0.7, first="CW-001", second="CW-002", status_code="200"),
    ]

    BiometricDedupeSimilarityPair.bulk_add_pairs(program, similarity_pairs, id_field_name="country_workspace_id")

    lower, higher = sorted([str(ind1.id), str(ind2.id)])
    assert program.deduplication_engine_similarity_pairs.count() == 1
    pair = program.deduplication_engine_similarity_pairs.get()
    assert str(pair.individual1_id) == lower
    assert str(pair.individual2_id) == higher
    assert pair.similarity_score == Decimal("70.00")
    assert pair.status_code == "200"


@pytest.mark.parametrize("dead_twin_field", ["withdrawn", "is_removed"])
def test_bulk_add_pairs_country_workspace_id_binds_live_row_not_dead_twin(
    biometric_deduplication_context: dict[str, object],
    dead_twin_field: str,
) -> None:
    program = biometric_deduplication_context["program"]
    live = IndividualFactory(
        id=uuid.UUID("00000000-0000-4000-8000-000000000001"),
        program=program,
        business_area=program.business_area,
        country_workspace_id="CW-001",
    )
    IndividualFactory(
        id=uuid.UUID("ffffffff-ffff-4fff-8fff-ffffffffffff"),
        program=program,
        business_area=program.business_area,
        country_workspace_id="CW-001",
        **{dead_twin_field: True},
    )
    other = IndividualFactory(program=program, business_area=program.business_area, country_workspace_id="CW-002")
    similarity_pairs = [
        SimilarityPair(score=0.7, first="CW-001", second="CW-002", status_code="200"),
    ]

    BiometricDedupeSimilarityPair.bulk_add_pairs(program, similarity_pairs, id_field_name="country_workspace_id")

    assert program.deduplication_engine_similarity_pairs.count() == 1
    pair = program.deduplication_engine_similarity_pairs.get()
    assert {str(pair.individual1_id), str(pair.individual2_id)} == {str(live.id), str(other.id)}


def test_bulk_add_pairs_country_workspace_id_skips_unknown_cw_id(
    biometric_deduplication_context: dict[str, object],
) -> None:
    program = biometric_deduplication_context["program"]
    IndividualFactory(program=program, business_area=program.business_area, country_workspace_id="CW-001")
    similarity_pairs = [
        SimilarityPair(score=0.7, first="CW-001", second="CW-DOES-NOT-EXIST", status_code="200"),
    ]

    BiometricDedupeSimilarityPair.bulk_add_pairs(program, similarity_pairs, id_field_name="country_workspace_id")

    assert program.deduplication_engine_similarity_pairs.count() == 0


def test_bulk_add_pairs_country_workspace_id_skips_self_pair(
    biometric_deduplication_context: dict[str, object],
) -> None:
    program = biometric_deduplication_context["program"]
    IndividualFactory(program=program, business_area=program.business_area, country_workspace_id="CW-001")
    similarity_pairs = [
        SimilarityPair(score=0.95, first="CW-001", second="CW-001", status_code="200"),
    ]

    BiometricDedupeSimilarityPair.bulk_add_pairs(program, similarity_pairs, id_field_name="country_workspace_id")

    assert program.deduplication_engine_similarity_pairs.count() == 0


def test_bulk_add_pairs_empty_input_short_circuits(
    biometric_deduplication_context: dict[str, object],
) -> None:
    program = biometric_deduplication_context["program"]

    BiometricDedupeSimilarityPair.bulk_add_pairs(program, [], id_field_name="country_workspace_id")

    assert program.deduplication_engine_similarity_pairs.count() == 0


@pytest.fixture
def merged_rdi_with_withdrawn_population_biometric_match(
    biometric_deduplication_context: dict[str, object],
) -> RegistrationDataImport:
    program = biometric_deduplication_context["program"]
    rdi = RegistrationDataImportFactory(
        program=program,
        business_area=program.business_area,
        status=RegistrationDataImport.MERGED,
    )
    rdi_individual = IndividualFactory(
        id=uuid.UUID("00000000-0000-4000-8000-000000000001"),
        program=program,
        business_area=program.business_area,
        registration_data_import=rdi,
    )
    withdrawn_population_individual = IndividualFactory(
        id=uuid.UUID("ffffffff-ffff-4fff-8fff-ffffffffffff"),
        program=program,
        business_area=program.business_area,
        withdrawn=True,
    )
    BiometricDeduplicationEngineSimilarityPairFactory(
        program=program,
        individual1=rdi_individual,
        individual2=withdrawn_population_individual,
        similarity_score=Decimal("95.00"),
        status_code=BiometricDedupeSimilarityPair.StatusCode.STATUS_200,
    )
    return rdi


@pytest.fixture
def ignore_withdraw_enabled(biometric_deduplication_context: dict[str, object]) -> None:
    business_area = biometric_deduplication_context["business_area"]
    business_area.deduplication_ignore_withdraw = True
    business_area.save(update_fields=["deduplication_ignore_withdraw"])


def test_create_grievance_tickets_for_biometric_duplicates_creates_ticket_for_withdrawn_match_by_default(
    merged_rdi_with_withdrawn_population_biometric_match: RegistrationDataImport,
) -> None:
    rdi = merged_rdi_with_withdrawn_population_biometric_match

    DeduplicationEngineService().create_grievance_tickets_for_biometric_duplicates(rdi)

    assert (
        GrievanceTicket.objects.filter(
            registration_data_import=rdi,
            issue_type=GrievanceTicket.ISSUE_TYPE_BIOMETRICS_SIMILARITY,
        ).count()
        == 1
    )


def test_create_grievance_tickets_for_biometric_duplicates_skips_withdrawn_match_when_ignore_withdraw(
    merged_rdi_with_withdrawn_population_biometric_match: RegistrationDataImport,
    ignore_withdraw_enabled: None,
) -> None:
    rdi = merged_rdi_with_withdrawn_population_biometric_match

    DeduplicationEngineService().create_grievance_tickets_for_biometric_duplicates(rdi)

    assert not GrievanceTicket.objects.filter(
        registration_data_import=rdi,
        issue_type=GrievanceTicket.ISSUE_TYPE_BIOMETRICS_SIMILARITY,
    ).exists()
