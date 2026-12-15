import logging
from typing import cast

from django.db import transaction

from hope.apps.household.documents import get_household_doc, get_individual_doc
from hope.apps.registration_data.services.deduplication_engine import (
    BiographicDeduplicationEngineService,
    BiometricDeduplicationEngineService,
)
from hope.apps.registration_data.tasks.rdi_merge import RdiMergeTask
from hope.apps.utils.elasticsearch_utils import remove_elasticsearch_documents_by_matching_ids
from hope.models import (
    PendingHousehold,
    PendingIndividual,
    RegistrationDataImport,
)

logger = logging.getLogger(__name__)


class FetchFindingsAndMergeRdi:
    _PROCESSABLE_STATUSES = [
        RegistrationDataImport.MERGE_SCHEDULED,
        RegistrationDataImport.MERGE_ERROR,
        RegistrationDataImport.IMPORT_ERROR,
    ]

    def execute(self, registration_data_import_id: str) -> bool:
        rdi = self._load_and_guard_rdi(registration_data_import_id)
        if rdi is None:
            return False

        dedupe_service, findings = self._fetch_biometric_findings(rdi)
        biographic_service = BiographicDeduplicationEngineService()
        biographic_findings = self._fetch_biographic_findings(rdi, biographic_service)

        try:
            with transaction.atomic():
                locked_rdi = self._lock_rdi(registration_data_import_id)
                if locked_rdi is None:
                    logger.info(f"RDI:{registration_data_import_id} is locked by another worker, skipping merge.")
                    return False
                self._transition_to_merging(locked_rdi)
                self._store_biometric_deduplication_results(locked_rdi, dedupe_service, findings)
                self._store_biographic_similarity_pairs(locked_rdi, biographic_service, biographic_findings)
                RdiMergeTask().execute(str(locked_rdi.id))
                logger.warning(
                    "#### HOPE merge done rdi=%s country_workspace_id=%s",
                    locked_rdi.id,
                    locked_rdi.country_workspace_id,
                )
        except Exception:
            logger.exception(
                f"RDI:{registration_data_import_id} failed during merge, removing Elasticsearch documents."
            )
            self._remove_es_docs(rdi)
            raise
        return True

    def _load_and_guard_rdi(self, registration_data_import_id: str | None) -> RegistrationDataImport | None:
        rdi = (
            RegistrationDataImport.objects.select_related("program")
            .filter(pk=registration_data_import_id, status__in=self._PROCESSABLE_STATUSES)
            .first()
        )
        if rdi is None:
            return None
        if rdi.country_workspace_id is None:
            logger.warning(
                f"RDI {registration_data_import_id} does not have country_workspace_id and can't be processed."
            )
            return None
        return rdi

    def _fetch_biometric_findings(
        self, rdi: RegistrationDataImport
    ) -> tuple[BiometricDeduplicationEngineService | None, list[dict] | None]:
        dedupe_service: BiometricDeduplicationEngineService | None = None
        findings: list[dict] | None = None
        if rdi.program.biometric_deduplication_enabled:
            dedupe_service = BiometricDeduplicationEngineService()
            findings = dedupe_service.get_rdi_biometric_findings(cast("str", rdi.country_workspace_id))
            logger.info(f"RDI:{rdi.id} fetched {len(findings)} biometric findings from Deduplication Engine")
            logger.warning(
                "#### HOPE biometric findings fetched rdi=%s country_workspace_id=%s findings=%s",
                rdi.id,
                rdi.country_workspace_id,
                len(findings),
            )
        return dedupe_service, findings

    def _fetch_biographic_findings(
        self, rdi: RegistrationDataImport, dedupe_service: BiographicDeduplicationEngineService
    ) -> list[dict]:
        findings = dedupe_service.get_rdi_biographic_findings(cast("str", rdi.country_workspace_id))
        logger.info(f"RDI:{rdi.id} fetched {len(findings)} biographic findings from Deduplication Engine")
        logger.warning(
            "#### HOPE biographic findings fetched rdi=%s country_workspace_id=%s findings=%s",
            rdi.id,
            rdi.country_workspace_id,
            len(findings),
        )
        return findings

    def _lock_rdi(self, registration_data_import_id: str) -> RegistrationDataImport | None:
        # Picked up by another worker between the pre-lock read and this lock.
        return (
            RegistrationDataImport.objects.select_for_update(skip_locked=True, of=("self",))
            .select_related("program")
            .filter(pk=registration_data_import_id, status__in=self._PROCESSABLE_STATUSES)
            .first()
        )

    def _transition_to_merging(self, rdi: RegistrationDataImport) -> None:
        registration_data_import_id = str(rdi.id)
        if rdi.status in (RegistrationDataImport.IMPORT_ERROR, RegistrationDataImport.MERGE_ERROR):
            self._reset_rdi_state_for_cw_retry(rdi)
        rdi.status = RegistrationDataImport.MERGING
        rdi.save(update_fields=["status"])
        logger.info(
            f"Country Workspace RDI:{registration_data_import_id} merging started "
            f"(country_workspace_id={rdi.country_workspace_id})"
        )

    def _store_biometric_deduplication_results(
        self,
        rdi: RegistrationDataImport,
        dedupe_service: BiometricDeduplicationEngineService | None,
        findings: list[dict] | None,
    ) -> None:
        if dedupe_service is not None and findings is not None:
            registration_data_import_id = str(rdi.id)
            hde_findings = dedupe_service.parse_findings(findings)
            dedupe_service.store_biometric_similarity_pairs(
                rdi.program, hde_findings, id_field_name="country_workspace_id"
            )
            logger.info(f"RDI:{registration_data_import_id} parsed {len(hde_findings)} biometric findings")
            dedupe_service.store_rdi_deduplication_statistics(rdi)
            logger.info(f"RDI:{registration_data_import_id} stored biometric deduplication statistics")
            logger.warning(
                "#### HOPE biometric pairs+stats stored rdi=%s country_workspace_id=%s findings=%s "
                "dedup_engine_batch_duplicates=%s dedup_engine_golden_record_duplicates=%s",
                rdi.id,
                rdi.country_workspace_id,
                len(hde_findings),
                rdi.dedup_engine_batch_duplicates,
                rdi.dedup_engine_golden_record_duplicates,
            )

    def _store_biographic_similarity_pairs(
        self,
        rdi: RegistrationDataImport,
        dedupe_service: BiographicDeduplicationEngineService,
        findings: list[dict],
    ) -> None:
        hde_findings = dedupe_service.parse_findings(findings)
        dedupe_service.store_biographic_similarity_pairs(rdi.program, hde_findings)
        logger.info(f"RDI:{rdi.id} parsed {len(hde_findings)} biographic findings")
        logger.warning(
            "#### HOPE biographic pairs stored rdi=%s country_workspace_id=%s findings=%s",
            rdi.id,
            rdi.country_workspace_id,
            len(hde_findings),
        )
        dedupe_service.store_biographic_deduplication_statistics(rdi)
        logger.info(f"RDI:{rdi.id} stored biographic deduplication statistics")
        logger.warning(
            "#### HOPE biographic stats stored rdi=%s country_workspace_id=%s batch_duplicates=%s batch_unique=%s "
            "golden_record_duplicates=%s golden_record_unique=%s",
            rdi.id,
            rdi.country_workspace_id,
            rdi.batch_duplicates,
            rdi.batch_unique,
            rdi.golden_record_duplicates,
            rdi.golden_record_unique,
        )

    def _reset_rdi_state_for_cw_retry(self, rdi: RegistrationDataImport) -> None:
        rdi.error_message = ""
        rdi.sentry_id = ""
        rdi.save(update_fields=["error_message", "sentry_id"])

    def _remove_es_docs(self, rdi: RegistrationDataImport) -> None:
        program_id = str(rdi.program_id)
        individual_ids = list(
            PendingIndividual.objects.filter(registration_data_import=rdi).values_list("id", flat=True)
        )
        household_ids = list(PendingHousehold.objects.filter(registration_data_import=rdi).values_list("id", flat=True))
        remove_elasticsearch_documents_by_matching_ids(individual_ids, get_individual_doc(program_id))
        remove_elasticsearch_documents_by_matching_ids(household_ids, get_household_doc(program_id))
