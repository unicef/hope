import contextlib
import logging
from typing import Any

from constance import config
from django.core.cache import cache
from django.db import transaction
from django.db.models import Prefetch, QuerySet
from django.utils import timezone

from hope.apps.activity_log.utils import copy_model_object
from hope.apps.core.utils import chunks
from hope.apps.grievance.models import GrievanceTicket
from hope.apps.grievance.services.needs_adjudication_ticket_services import (
    create_needs_adjudication_tickets,
)
from hope.apps.household.celery_tasks import recalculate_population_fields_async_task
from hope.apps.household.const import (
    DUPLICATE,
    NEEDS_ADJUDICATION,
)
from hope.apps.household.documents import (
    get_household_doc,
    get_individual_doc,
)
from hope.apps.registration_data.celery_tasks import deduplicate_documents_for_rdi
from hope.apps.registration_data.services.deduplication_engine import (
    DeduplicationEngineService,
)
from hope.apps.registration_data.signals import rdi_merged
from hope.apps.registration_data.tasks.deduplicate import DeduplicateTask
from hope.apps.sanction_list.tasks.check_against_sanction_list_pre_merge import (
    check_against_sanction_list_pre_merge,
)
from hope.apps.utils.elasticsearch_utils import (
    MAX_TERMS_COUNT,
    remove_elasticsearch_documents_by_matching_ids,
)
from hope.apps.utils.querysets import evaluate_qs
from hope.models import (
    Document,
    Household,
    HouseholdCollection,
    Individual,
    IndividualCollection,
    IndividualIdentity,
    KoboImportedSubmission,
    PendingAccount,
    PendingDocument,
    PendingHousehold,
    PendingIndividual,
    PendingIndividualRoleInHousehold,
    RegistrationDataImport,
    log_create,
)
from hope.models.utils import MergeStatusModel

logger = logging.getLogger(__name__)


class RdiMergeTask:
    def _detect_collisions(self, obj_hct: RegistrationDataImport, household_ids: list) -> tuple[list, list, list]:
        """Return ids of incoming households to merge, of those that collide, and of the population ones they hit."""
        collision_detector = obj_hct.program.collision_detector

        household_ids_to_exclude = []
        collided_ids = set()
        for ids in chunks(household_ids, 1000):
            for household in PendingHousehold.objects.filter(id__in=ids).only("id", "identification_key"):
                if collided_id := collision_detector.detect_collision(household):
                    household_ids_to_exclude.append(household.id)
                    collided_ids.add(collided_id)
        households_to_merge_ids = list(set(household_ids) - set(household_ids_to_exclude))
        return households_to_merge_ids, household_ids_to_exclude, list(collided_ids)

    def _process_collisions(
        self, obj_hct: RegistrationDataImport, household_ids_to_exclude: list, collided_ids: list
    ) -> list[int]:
        """Merge the colliding households into the population and return ids of the biometric pairs moved with them."""
        collision_detector = obj_hct.program.collision_detector

        # acquire all collision-target locks up front in one pk-ordered statement, to avoid
        # deadlocks; the writes below can then run in any order
        evaluate_qs(Household.objects.filter(id__in=collided_ids).select_for_update().only("pk").order_by("pk"))
        for ids in chunks(household_ids_to_exclude, 1000):
            for household in PendingHousehold.objects.filter(id__in=ids):
                collision_detector.update_household(household)

        obj_hct.extra_hh_rdis.add(*collided_ids)
        # the collision writes with QuerySet.update(), which does not refresh the index
        self._index_individuals(obj_hct, Individual.objects.filter(household_id__in=collided_ids))
        self._index_households(obj_hct, Household.objects.filter(id__in=collided_ids))
        return collision_detector.moved_biometric_pair_ids

    def _update_merge_statuses(self, households_to_merge_ids: list, individuals_to_merge_ids: list) -> None:
        dmds = PendingAccount.objects.filter(individual_id__in=individuals_to_merge_ids).select_related(
            "account_type", "individual__program"
        )
        PendingAccount.validate_uniqueness(dmds)
        dmds.update(rdi_merge_status=MergeStatusModel.MERGED)
        PendingIndividualRoleInHousehold.objects.filter(
            household_id__in=households_to_merge_ids, individual_id__in=individuals_to_merge_ids
        ).update(rdi_merge_status=MergeStatusModel.MERGED)
        PendingDocument.objects.filter(individual_id__in=individuals_to_merge_ids).update(
            rdi_merge_status=MergeStatusModel.MERGED
        )
        PendingIndividualRoleInHousehold.objects.filter(individual_id__in=individuals_to_merge_ids).update(
            rdi_merge_status=MergeStatusModel.MERGED
        )
        PendingHousehold.objects.filter(id__in=households_to_merge_ids).update(
            rdi_merge_status=MergeStatusModel.MERGED,
            updated_at=timezone.now(),
        )
        PendingIndividual.objects.filter(id__in=individuals_to_merge_ids).update(
            rdi_merge_status=MergeStatusModel.MERGED,
            updated_at=timezone.now(),
        )

    def _clear_cache(self, business_area_slug: str) -> None:
        with contextlib.suppress(ConnectionError, AttributeError):
            for key in cache.keys("*"):
                if key.startswith(
                    (
                        f"count_{business_area_slug}_HouseholdNodeConnection",
                        f"count_{business_area_slug}_IndividualNodeConnection",
                    )
                ):
                    cache.delete(key)

    def _create_adjudication_tickets_from_deduplication_engine_findings(
        self, obj_hct: RegistrationDataImport, moved_biometric_pair_ids: list[int]
    ) -> None:
        if obj_hct.program is not None and obj_hct.program.biometric_deduplication_enabled:
            dedupe_service = DeduplicationEngineService()
            dedupe_service.create_grievance_tickets_for_biometric_duplicates(obj_hct, moved_biometric_pair_ids)

    def _run_deduplication(
        self, obj_hct: RegistrationDataImport, individuals: QuerySet, registration_data_import_id: str
    ) -> None:
        business_area = obj_hct.business_area
        if business_area is None:
            raise ValueError("RDI business_area must not be None")
        DeduplicateTask(business_area.slug, obj_hct.program.id).deduplicate_individuals_against_population(individuals)
        logger.info(f"RDI:{registration_data_import_id} Deduplicated {len(individuals)} individuals")

        golden_record_duplicates = Individual.objects.filter(
            registration_data_import=obj_hct,
            deduplication_golden_record_status=DUPLICATE,
        ).select_related("household__admin2", "program")
        logger.info(f"RDI:{registration_data_import_id} Found {len(golden_record_duplicates)} duplicates")
        create_needs_adjudication_tickets(
            golden_record_duplicates,
            "duplicates",
            business_area,
            registration_data_import=obj_hct,
            issue_type=GrievanceTicket.ISSUE_TYPE_BIOGRAPHICAL_DATA_SIMILARITY,
        )
        logger.info(f"RDI:{registration_data_import_id} Created tickets for {len(golden_record_duplicates)} duplicates")

        needs_adjudication = Individual.objects.filter(
            registration_data_import=obj_hct,
            deduplication_golden_record_status=NEEDS_ADJUDICATION,
        ).select_related("household__admin2", "program")
        logger.info(f"RDI:{registration_data_import_id} Found {len(needs_adjudication)} needs adjudication")
        create_needs_adjudication_tickets(
            needs_adjudication,
            "possible_duplicates",
            business_area,
            registration_data_import=obj_hct,
            issue_type=GrievanceTicket.ISSUE_TYPE_BIOGRAPHICAL_DATA_SIMILARITY,
        )
        logger.info(
            f"RDI:{registration_data_import_id} Created tickets for {len(needs_adjudication)} needs adjudication"
        )

    def execute(self, registration_data_import_id: str) -> None:
        try:
            obj_hct = RegistrationDataImport.objects.select_related("program").get(id=registration_data_import_id)
            households = PendingHousehold.objects.filter(registration_data_import=obj_hct)

            individuals = PendingIndividual.objects.filter(registration_data_import=obj_hct).order_by(
                "first_registration_date"
            )
            individual_ids = list(individuals.values_list("id", flat=True))
            household_ids = list(households.values_list("id", flat=True))
            if not individual_ids and not household_ids:
                # empty RDI, nothing to merge, happens when all households have extra_rdi
                obj_hct.status = RegistrationDataImport.MERGED
                obj_hct.save()
                return

            # detected before the first write, so any failure below restores these households in the index
            households_to_merge_ids, household_ids_to_exclude, collided_ids = self._detect_collisions(
                obj_hct, household_ids
            )
            try:
                with transaction.atomic():
                    moved_biometric_pair_ids = self._process_collisions(obj_hct, household_ids_to_exclude, collided_ids)
                    individuals_to_merge_ids = list(
                        Individual.all_objects.filter(registration_data_import=obj_hct, id__in=individual_ids)
                        .exclude(household__in=household_ids_to_exclude)
                        .values_list("id", flat=True)
                    )

                    old_obj_hct = copy_model_object(obj_hct)

                    transaction.on_commit(
                        lambda: recalculate_population_fields_async_task(
                            [str(household_id) for household_id in households_to_merge_ids + collided_ids],
                            str(obj_hct.program_id),
                        )
                    )
                    logger.info(
                        f"RDI:{registration_data_import_id}"
                        f" Recalculated population fields for {len(households_to_merge_ids)}"
                        f" households scheduled."
                    )
                    kobo_submissions = self._create_kobo_submissions(households, obj_hct)
                    logger.info(f"RDI:{registration_data_import_id} Created {len(kobo_submissions)} kobo submissions")
                    logger.info(
                        f"RDI:{registration_data_import_id}"
                        f" Populated index for {len(households_to_merge_ids)} households"
                    )

                    self._update_merge_statuses(households_to_merge_ids, individuals_to_merge_ids)
                    self._populate_index_individuals(obj_hct)

                    # lock households before individuals - same order as recalculate_data, to avoid deadlocks
                    households = evaluate_qs(
                        Household.objects.filter(registration_data_import=obj_hct)
                        .select_related("household_collection", "business_area")
                        .select_for_update(of=("self",))
                        .order_by("pk")
                    )
                    individuals = evaluate_qs(
                        Individual.objects.filter(registration_data_import=obj_hct)
                        .select_for_update(of=("self",))
                        .order_by("pk")
                    )

                    if not obj_hct.business_area.postpone_deduplication and len(individuals):
                        self._run_deduplication(obj_hct, individuals, registration_data_import_id)

                    # SANCTION LIST CHECK
                    if obj_hct.should_check_against_sanction_list() and obj_hct.program.sanction_lists.exists():
                        logger.info(f"RDI:{registration_data_import_id} Checking against sanction list")
                        self._check_against_sanction_list(obj_hct, individuals_to_merge_ids, collided_ids)
                        logger.info(f"RDI:{registration_data_import_id} Checked against sanction list")

                    deduplicate_documents_for_rdi(str(obj_hct.id))
                    self._create_adjudication_tickets_from_deduplication_engine_findings(
                        obj_hct, moved_biometric_pair_ids
                    )

                    obj_hct.status = RegistrationDataImport.MERGED
                    obj_hct.save()
                    obj_hct.update_duplicates_against_population_statistics()
                    # create household and individual collections - only for Program Population Import
                    if obj_hct.data_source == RegistrationDataImport.PROGRAM_POPULATION:
                        self._update_household_collections(households, obj_hct)
                        self._update_individual_collections(individuals, obj_hct)

                    self._populate_index_households(obj_hct)
                    logger.info(f"RDI:{registration_data_import_id} Populated index for {len(individuals)} individuals")

                    rdi_merged.send(sender=obj_hct.__class__, instance=obj_hct)
                    logger.info(f"RDI:{registration_data_import_id} Saved registration data import")

                    log_create(
                        RegistrationDataImport.ACTIVITY_LOG_MAPPING,
                        "business_area",
                        None,
                        obj_hct.program_id,
                        old_object=old_obj_hct,
                        new_object=obj_hct,
                    )

            except Exception:
                self._restore_index_after_failed_merge(obj_hct, individual_ids, household_ids, collided_ids)
                raise

            self._clear_cache(obj_hct.business_area.slug)

        except Exception as e:
            logger.warning(e)
            raise

    def _restore_index_after_failed_merge(
        self, obj_hct: RegistrationDataImport, individual_ids: list, household_ids: list, collided_ids: list
    ) -> None:
        # remove es individuals and households if exists
        remove_elasticsearch_documents_by_matching_ids(individual_ids, get_individual_doc(str(obj_hct.program.id)))
        remove_elasticsearch_documents_by_matching_ids(household_ids, get_household_doc(str(obj_hct.program.id)))
        # the collision already indexed its data on population records the rollback restored
        self._index_individuals(obj_hct, Individual.objects.filter(household_id__in=collided_ids))
        self._index_households(obj_hct, Household.objects.filter(id__in=collided_ids))

    def _check_against_sanction_list(
        self, obj_hct: RegistrationDataImport, individuals_to_merge_ids: list, collided_ids: list
    ) -> None:
        """Screen the merged individuals and the members of households a collision updated."""
        if individuals_to_merge_ids:
            check_against_sanction_list_pre_merge(
                program_id=obj_hct.program.id,
                registration_data_import=obj_hct,
                individuals_ids=individuals_to_merge_ids,
            )
        collided_individuals_ids = list(
            Individual.objects.filter(household_id__in=collided_ids).values_list("id", flat=True)
        )
        for ids in chunks(collided_individuals_ids, MAX_TERMS_COUNT):
            check_against_sanction_list_pre_merge(
                program_id=obj_hct.program.id,
                registration_data_import=obj_hct,
                individuals_ids=ids,
                scope_to_registration_data_import=False,
            )

    def _populate_index_individuals(self, obj_hct: RegistrationDataImport) -> None:
        self._index_individuals(obj_hct, Individual.objects.filter(registration_data_import=obj_hct))

    def _index_individuals(self, obj_hct: RegistrationDataImport, individuals: QuerySet[Individual]) -> None:
        if not config.IS_ELASTICSEARCH_ENABLED:
            return
        get_individual_doc(str(obj_hct.program.id))().update(
            individuals.select_related("household__admin1", "household__admin2", "business_area").prefetch_related(
                Prefetch(
                    "documents",
                    queryset=Document.objects.select_related("type", "country"),
                ),
                Prefetch(
                    "identities",
                    queryset=IndividualIdentity.objects.select_related("partner"),
                ),
            )
        )

    def _populate_index_households(self, obj_hct: RegistrationDataImport) -> None:
        self._index_households(obj_hct, Household.objects.filter(registration_data_import=obj_hct))

    def _index_households(self, obj_hct: RegistrationDataImport, households: QuerySet[Household]) -> None:
        if not config.IS_ELASTICSEARCH_ENABLED:
            return
        get_household_doc(str(obj_hct.program.id))().update(
            households.select_related("head_of_household", "admin1", "admin2", "business_area").prefetch_related(
                Prefetch(
                    "head_of_household__documents",
                    queryset=Document.objects.select_related("type", "country"),
                )
            )
        )

    def _create_kobo_submissions(self, households: QuerySet[Any, Any], obj_hct: RegistrationDataImport) -> list[Any]:
        kobo_submissions = []
        for household in households.only("kobo_submission_uuid", "detail_id", "kobo_submission_time"):
            kobo_submission_uuid = household.kobo_submission_uuid
            kobo_asset_id = household.detail_id
            kobo_submission_time = household.kobo_submission_time
            if kobo_submission_uuid and kobo_asset_id and kobo_submission_time:
                submission = KoboImportedSubmission(
                    kobo_submission_uuid=kobo_submission_uuid,
                    kobo_asset_id=kobo_asset_id,
                    kobo_submission_time=kobo_submission_time,
                    registration_data_import=obj_hct,
                    imported_household=household,
                )
                kobo_submissions.append(submission)
        if kobo_submissions:
            KoboImportedSubmission.objects.bulk_create(kobo_submissions)
        return kobo_submissions

    def _update_household_collections(self, households: QuerySet[Household], rdi: RegistrationDataImport) -> None:
        households_to_update = []
        # if there are at least 2 households with the same unicef_id, they already have a collection -
        # and new representation will be added to it
        # if this is the 2nd representation -
        # the collection is created now for the new representation and the existing one
        new_unicef_ids = [h.unicef_id for h in households]
        existing_households_by_unicef_id: dict[str, Household] = {
            h.unicef_id: h
            for h in Household.objects.filter(
                unicef_id__in=new_unicef_ids,
                business_area=rdi.business_area,
            )
            .exclude(registration_data_import=rdi)
            .select_related("household_collection")
        }

        for household in households:
            household_from_collection = existing_households_by_unicef_id.get(household.unicef_id or "")
            if household_from_collection:
                if collection := household_from_collection.household_collection:
                    household.household_collection = collection
                    households_to_update.append(household)
                else:
                    household_collection = HouseholdCollection.objects.create()
                    household.household_collection = household_collection
                    household_from_collection.household_collection = household_collection
                    households_to_update.append(household)
                    households_to_update.append(household_from_collection)

        Household.all_objects.bulk_update(households_to_update, ["household_collection"])

    def _update_individual_collections(self, individuals: QuerySet[Individual], rdi: RegistrationDataImport) -> None:
        individuals_to_update = []
        individuals_list = list(individuals)
        new_unicef_ids = [ind.unicef_id for ind in individuals_list]
        existing_individuals_by_unicef_id: dict[str, Individual] = {
            ind.unicef_id: ind
            for ind in Individual.objects.filter(
                unicef_id__in=new_unicef_ids,
                business_area=rdi.business_area,
            )
            .exclude(registration_data_import=rdi)
            .select_related("individual_collection")
        }

        for individual in individuals_list:
            # find other individual with the same unicef_id and group them in the same collection
            individual_from_collection = existing_individuals_by_unicef_id.get(individual.unicef_id or "")
            if individual_from_collection:
                if collection := individual_from_collection.individual_collection:
                    individual.individual_collection = collection
                    individuals_to_update.append(individual)
                else:
                    individual_collection = IndividualCollection.objects.create()
                    individual.individual_collection = individual_collection
                    individual_from_collection.individual_collection = individual_collection

                    individuals_to_update.append(individual_from_collection)
                    individuals_to_update.append(individual)
        Individual.all_objects.bulk_update(individuals_to_update, ["individual_collection"])
