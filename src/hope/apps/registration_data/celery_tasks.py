from contextlib import contextmanager
import logging
from typing import TYPE_CHECKING, Any

from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from hope.apps.core.celery import app
from hope.apps.registration_data.exceptions import (
    AlreadyRunningError,
    WrongStatusError,
)
from hope.apps.registration_data.signals import invalidate_rdi_cache
from hope.apps.registration_data.tasks.deduplicate import HardDocumentDeduplication
from hope.apps.registration_data.tasks.rdi_program_population_create import (
    RdiProgramPopulationCreateTask,
)
from hope.apps.utils.sentry import set_sentry_business_area_tag
from hope.models import AsyncRetryJob, Document, PeriodicAsyncJob, Program, RegistrationDataImport

if TYPE_CHECKING:
    from django.db.models import QuerySet

logger = logging.getLogger(__name__)


RDI_XLSX_IMPORT_LOCK_PREFIX = "registration_xlsx_import_async_task-"
RDI_PROGRAM_POPULATION_IMPORT_LOCK_PREFIX = "registration_program_population_import_async_task-"
RDI_KOBO_IMPORT_LOCK_PREFIX = "registration_kobo_import_async_task-"
RDI_MERGE_LOCK_PREFIX = "merge_registration_data_import_async_task-"
DEDUPLICATE_DOCUMENTS_LOCK_KEY = "deduplicate_documents"
FETCH_FINDINGS_AND_MERGE_RDI_LOCK_PREFIX = "fetch_findings_and_merge_rdi-program-"
HDE_PUSH_WAITING_KEY = "push_hde_individual_changes-waiting"
# If a queued push gets lost, new ones can be queued again after that long.
HDE_PUSH_WAITING_TIMEOUT_SECONDS = 15 * 60


def _capture_exception(e: BaseException) -> str | None:
    try:
        from sentry_sdk import capture_exception

        return capture_exception(e)
    except Exception as exc:
        logger.exception(exc)
        return "N/A"


def handle_rdi_exception(rdi_id: str, e: BaseException, new_status: str = RegistrationDataImport.IMPORT_ERROR) -> None:
    err = _capture_exception(e)
    rdi = RegistrationDataImport.objects.get(id=rdi_id)
    rdi.status = new_status
    rdi.sentry_id = err
    rdi.error_message = str(e)
    rdi.save(update_fields=["status", "sentry_id", "error_message"])


@contextmanager
def locked_cache(key: int | str, timeout: int = 60 * 60 * 24) -> Any:
    now = timezone.now()
    acquired = False
    try:
        acquired = cache.get_or_set(key, now, timeout=timeout) == now

        if acquired:
            logger.info(f"Task with key {key} started")
            yield True
        else:
            logger.info(f"Task with key {key} is already running")
            yield False
    finally:
        if acquired:
            cache.delete(key)
            logger.info(f"Task with key {key} finished")


def registration_xlsx_import_async_task_action(job: AsyncRetryJob) -> bool:
    try:
        from hope.apps.registration_data.tasks.rdi_xlsx_create import (
            RdiXlsxCreateTask,
        )
        from hope.apps.registration_data.tasks.rdi_xlsx_people_create import (
            RdiXlsxPeopleCreateTask,
        )
        from hope.models import Program

        registration_data_import_id = job.config["registration_data_import_id"]
        import_data_id = job.config["import_data_id"]
        business_area_id = job.config["business_area_id"]
        program_id = job.config["program_id"]

        with locked_cache(key=f"{RDI_XLSX_IMPORT_LOCK_PREFIX}{registration_data_import_id}") as locked:
            if not locked:
                raise AlreadyRunningError(
                    f"Task with key registration_xlsx_import_async_task"
                    f" {registration_data_import_id} is already running"
                )
            rdi = RegistrationDataImport.objects.get(id=registration_data_import_id)
            set_sentry_business_area_tag(rdi.business_area.name)
            if rdi.status not in (
                RegistrationDataImport.IMPORT_SCHEDULED,
                RegistrationDataImport.IMPORT_ERROR,
            ):
                raise WrongStatusError("Rdi is not in status IMPORT_SCHEDULED while trying to import")
            rdi.status = RegistrationDataImport.IMPORTING
            rdi.save()

            program = Program.objects.get(id=program_id)
            is_social_worker_program = program.is_social_worker_program

            if is_social_worker_program:
                RdiXlsxPeopleCreateTask().execute(
                    registration_data_import_id=registration_data_import_id,
                    import_data_id=import_data_id,
                    business_area_id=business_area_id,
                    program_id=str(program_id),
                )
            else:
                RdiXlsxCreateTask().execute(
                    registration_data_import_id=registration_data_import_id,
                    import_data_id=import_data_id,
                    business_area_id=business_area_id,
                    program_id=str(program_id),
                )
            return True
    except (WrongStatusError, AlreadyRunningError) as exc:
        logger.info(str(exc))
        return True
    except Exception as exc:  # noqa
        handle_rdi_exception(job.config["registration_data_import_id"], exc)
        raise


def registration_xlsx_import_async_task(
    registration_data_import: RegistrationDataImport,
    import_data_id: str,
    business_area_id: str,
    program_id: str,
    requeue: bool = False,
) -> None:
    registration_data_import_id = str(registration_data_import.id)
    config = {
        "registration_data_import_id": registration_data_import_id,
        "import_data_id": import_data_id,
        "business_area_id": business_area_id,
        "program_id": program_id,
    }
    enqueue = AsyncRetryJob.requeue if requeue else AsyncRetryJob.queue_task
    enqueue(
        instance=registration_data_import,
        job_name=registration_xlsx_import_async_task.__name__,
        program=registration_data_import.program,
        action="hope.apps.registration_data.celery_tasks.registration_xlsx_import_async_task_action",
        config=config,
        group_key="registration_data",
        description=f"Import registration xlsx for {registration_data_import_id}",
    )


def registration_program_population_import_async_task_action(job: AsyncRetryJob) -> bool:
    try:
        registration_data_import_id = job.config["registration_data_import_id"]
        cache_key = f"{RDI_PROGRAM_POPULATION_IMPORT_LOCK_PREFIX}{registration_data_import_id}"
        with locked_cache(key=cache_key) as locked:
            if not locked:
                raise AlreadyRunningError(f"Task with key {cache_key} is already running")

            rdi = RegistrationDataImport.objects.get(id=registration_data_import_id)
            set_sentry_business_area_tag(rdi.business_area.name)
            if rdi.status not in (
                RegistrationDataImport.IMPORT_SCHEDULED,
                RegistrationDataImport.IMPORT_ERROR,
            ):
                raise WrongStatusError("Rdi is not in status IMPORT_SCHEDULED while trying to import")
            rdi.status = RegistrationDataImport.IMPORTING
            rdi.save()

            RdiProgramPopulationCreateTask().execute(
                registration_data_import_id=registration_data_import_id,
                business_area_id=job.config["business_area_id"],
                import_from_program_id=job.config["import_from_program_id"],
                import_to_program_id=job.config["import_to_program_id"],
            )
            return True
    except (WrongStatusError, AlreadyRunningError) as exc:
        logger.info(str(exc))
        return True
    except RegistrationDataImport.DoesNotExist:
        raise
    except Exception as exc:  # noqa
        logger.warning(exc)
        handle_rdi_exception(job.config["registration_data_import_id"], exc)
        raise


def registration_program_population_import_async_task(
    registration_data_import: RegistrationDataImport,
    business_area_id: str,
    import_from_program_id: str,
    import_to_program_id: str,
) -> None:
    registration_data_import_id = str(registration_data_import.id)
    config = {
        "registration_data_import_id": registration_data_import_id,
        "business_area_id": business_area_id,
        "import_from_program_id": import_from_program_id,
        "import_to_program_id": import_to_program_id,
    }
    AsyncRetryJob.queue_task(
        instance=registration_data_import,
        job_name=registration_program_population_import_async_task.__name__,
        program=registration_data_import.program,
        action="hope.apps.registration_data.celery_tasks.registration_program_population_import_async_task_action",
        config=config,
        group_key="registration_data",
        description=f"Import registration program population for {registration_data_import_id}",
    )


def registration_kobo_import_async_task_action(job: AsyncRetryJob) -> bool:
    try:
        from hope.apps.registration_data.tasks.rdi_kobo_create import (
            RdiKoboCreateTask,
        )

        registration_data_import_id = job.config["registration_data_import_id"]
        import_data_id = job.config["import_data_id"]
        business_area_id = job.config["business_area_id"]
        program_id = job.config["program_id"]

        with locked_cache(key=f"{RDI_KOBO_IMPORT_LOCK_PREFIX}{registration_data_import_id}") as locked:
            if not locked:
                raise AlreadyRunningError(
                    f"Task with key registration_kobo_import_async_task"
                    f" {registration_data_import_id} is already running"
                )
            rdi = RegistrationDataImport.objects.get(id=registration_data_import_id)
            if rdi.status not in (
                RegistrationDataImport.IMPORT_SCHEDULED,
                RegistrationDataImport.IMPORT_ERROR,
            ):
                raise WrongStatusError(
                    f"Rdi is in status {rdi.status}, expected "
                    f"{RegistrationDataImport.IMPORT_SCHEDULED} or {RegistrationDataImport.IMPORT_ERROR} to import"
                )

            RdiKoboCreateTask(
                registration_data_import_id=registration_data_import_id,
                business_area_id=business_area_id,
            ).execute(
                import_data_id=import_data_id,
                program_id=program_id,
            )
            return True
    except (WrongStatusError, AlreadyRunningError) as exc:
        logger.info(str(exc))
        return True
    except Exception as exc:  # noqa
        logger.warning(exc)
        handle_rdi_exception(job.config["registration_data_import_id"], exc)
        raise


def registration_kobo_import_async_task(
    registration_data_import: RegistrationDataImport,
    import_data_id: str,
    business_area_id: str,
    program_id: str,
    requeue: bool = False,
) -> None:
    registration_data_import_id = str(registration_data_import.id)
    config = {
        "registration_data_import_id": registration_data_import_id,
        "import_data_id": import_data_id,
        "business_area_id": business_area_id,
        "program_id": program_id,
    }
    enqueue = AsyncRetryJob.requeue if requeue else AsyncRetryJob.queue_task
    enqueue(
        instance=registration_data_import,
        job_name=registration_kobo_import_async_task.__name__,
        program=registration_data_import.program,
        action="hope.apps.registration_data.celery_tasks.registration_kobo_import_async_task_action",
        config=config,
        group_key="registration_data",
        description=f"Import Kobo registration data for {registration_data_import_id}",
    )


def registration_kobo_import_hourly_async_task_action(job: AsyncRetryJob | None = None) -> None:
    from hope.apps.registration_data.tasks.rdi_kobo_create import (
        RdiKoboCreateTask,
    )

    not_started_rdi = (
        RegistrationDataImport.objects.select_related("business_area", "program", "import_data")
        .filter(status=RegistrationDataImport.LOADING)
        .first()
    )
    if not_started_rdi is None:
        return
    business_area = not_started_rdi.business_area
    program_id = not_started_rdi.program.id
    set_sentry_business_area_tag(business_area.name)

    RdiKoboCreateTask(
        registration_data_import_id=str(not_started_rdi.id),
        business_area_id=str(business_area.id),
    ).execute(
        import_data_id=str(not_started_rdi.import_data.id),
        program_id=str(program_id),
    )


@app.task()
def registration_kobo_import_hourly_async_task() -> None:
    AsyncRetryJob.queue_task(
        job_name=registration_kobo_import_hourly_async_task.__name__,
        action="hope.apps.registration_data.celery_tasks.registration_kobo_import_hourly_async_task_action",
        config={},
        group_key="registration_data",
        description="Import hourly Kobo registration data",
    )


def merge_registration_data_import_async_task_action(job: AsyncRetryJob) -> bool:
    registration_data_import_id = job.config["registration_data_import_id"]
    logger.info(
        f"merge_registration_data_import_async_task started for"
        f" registration_data_import_id: {registration_data_import_id}"
    )
    with locked_cache(key=f"{RDI_MERGE_LOCK_PREFIX}{registration_data_import_id}") as locked:
        if not locked:
            return True
        from hope.apps.registration_data.tasks.rdi_merge import RdiMergeTask
        from hope.models import RegistrationDataImport

        try:
            obj_hct = RegistrationDataImport.objects.get(id=registration_data_import_id)
            set_sentry_business_area_tag(obj_hct.business_area.name)

            obj_hct.status = RegistrationDataImport.MERGING
            obj_hct.save(update_fields=["status"])

            RdiMergeTask().execute(registration_data_import_id)
        except Exception as e:  # noqa
            logger.exception(e)
            RegistrationDataImport.objects.filter(
                id=registration_data_import_id,
            ).update(status=RegistrationDataImport.MERGE_ERROR, error_message=str(e))
            raise

    logger.info(
        f"merge_registration_data_import_async_task finished for"
        f" registration_data_import_id: {registration_data_import_id}"
    )
    return True


def merge_registration_data_import_async_task(registration_data_import: RegistrationDataImport) -> None:
    registration_data_import_id = str(registration_data_import.id)
    config = {"registration_data_import_id": registration_data_import_id}
    AsyncRetryJob.queue_task(
        instance=registration_data_import,
        job_name=merge_registration_data_import_async_task.__name__,
        program=registration_data_import.program,
        action="hope.apps.registration_data.celery_tasks.merge_registration_data_import_async_task_action",
        config=config,
        group_key="registration_data",
        description=f"Merge registration data import {registration_data_import_id}",
    )


def rdi_deduplication_async_task_action(job: AsyncRetryJob) -> None:
    try:
        from hope.apps.registration_data.tasks.deduplicate import DeduplicateTask

        rdi_obj = RegistrationDataImport.objects.get(id=job.config["registration_data_import_id"])
        program_id = rdi_obj.program.id
        set_sentry_business_area_tag(rdi_obj.business_area.slug)
        with transaction.atomic():
            DeduplicateTask(rdi_obj.business_area.slug, program_id).deduplicate_pending_individuals(
                registration_data_import=rdi_obj
            )
    except Exception as exc:  # noqa
        handle_rdi_exception(job.config["registration_data_import_id"], exc)
        raise


def rdi_deduplication_async_task(registration_data_import: RegistrationDataImport) -> None:
    config = {"registration_data_import_id": str(registration_data_import.id)}
    AsyncRetryJob.queue_task(
        instance=registration_data_import,
        job_name=rdi_deduplication_async_task.__name__,
        program=registration_data_import.program,
        action="hope.apps.registration_data.celery_tasks.rdi_deduplication_async_task_action",
        config=config,
        group_key="registration_data",
        description=f"Deduplicate registration data import {str(registration_data_import.id)}",
    )


def pull_kobo_submissions_async_task_action(job: AsyncRetryJob) -> dict:
    from hope.models import KoboImportData

    kobo_import_data = KoboImportData.objects.get(id=job.config["import_data_id"])
    program = Program.objects.get(id=job.config["program_id"])
    set_sentry_business_area_tag(kobo_import_data.business_area_slug)
    from hope.apps.registration_data.tasks.pull_kobo_submissions import (
        PullKoboSubmissions,
    )

    try:
        return PullKoboSubmissions().execute(kobo_import_data, program)
    except Exception as exc:  # noqa
        KoboImportData.objects.filter(
            id=kobo_import_data.id,
        ).update(status=KoboImportData.STATUS_ERROR, error=str(exc))
        raise


def pull_kobo_submissions_async_task(import_data_id: str, program_id: str) -> None:
    config = {
        "import_data_id": import_data_id,
        "program_id": program_id,
    }
    AsyncRetryJob.queue_task(
        job_name=pull_kobo_submissions_async_task.__name__,
        program_id=program_id,
        action="hope.apps.registration_data.celery_tasks.pull_kobo_submissions_async_task_action",
        config=config,
        group_key="registration_data",
        description=f"Pull Kobo submissions for import data {import_data_id}",
    )


def validate_xlsx_import_async_task_action(job: AsyncRetryJob) -> dict:
    from hope.apps.registration_data.tasks.validate_xlsx_import import (
        ValidateXlsxImport,
    )
    from hope.models import ImportData, Program

    import_data = ImportData.objects.get(id=job.config["import_data_id"])
    program = Program.objects.get(id=job.config["program_id"])
    set_sentry_business_area_tag(import_data.business_area_slug)
    try:
        return ValidateXlsxImport().execute(import_data, program)
    except Exception as exc:  # noqa
        ImportData.objects.filter(
            id=import_data.id,
        ).update(status=ImportData.STATUS_ERROR, error=str(exc))
        raise


def validate_xlsx_import_async_task(import_data_id: str, program_id: str) -> None:
    config = {
        "import_data_id": import_data_id,
        "program_id": program_id,
    }
    AsyncRetryJob.queue_task(
        job_name=validate_xlsx_import_async_task.__name__,
        program_id=program_id,
        action="hope.apps.registration_data.celery_tasks.validate_xlsx_import_async_task_action",
        config=config,
        group_key="registration_data",
        description=f"Validate XLSX import {import_data_id}",
    )


def check_and_set_taxid(queryset: "QuerySet") -> dict:
    qs = queryset.filter(unique_field__isnull=True)
    results = {"updated": [], "processed": [], "errors": []}
    for record in qs.iterator(chunk_size=1000):
        try:
            for individual in record.fields["individuals"]:
                if individual["role_i_c"] == "y":
                    record.unique_field = individual["tax_id_no_i_c"]
                    record.save(update_fields=["unique_field"])
                    results["updated"].append(record.pk)
                    break
            results["processed"].append(record.pk)

        except Exception as e:  # noqa
            results["errors"].append(f"Record: {record.pk} - {e.__class__.__name__}: {str(e)}")
    return results


def deduplicate_documents_for_rdi(rdi_id: str) -> bool:
    with locked_cache(key=DEDUPLICATE_DOCUMENTS_LOCK_KEY) as locked:
        if not locked:
            return True
        rdi = RegistrationDataImport.objects.get(id=rdi_id)
        with transaction.atomic():
            documents_query = Document.objects.filter(
                status=Document.STATUS_PENDING, individual__registration_data_import=rdi
            )
            HardDocumentDeduplication().deduplicate(
                documents_query,
                registration_data_import=rdi,
            )
    return True


def mark_merge_error_if_still_owned(rdi_id: str, exc: BaseException) -> bool:
    """Park the RDI in MERGE_ERROR unless it left the merge queue. True when written.

    Check and write are one UPDATE, so a concurrent CW reset to DELETE_SCHEDULED is not overwritten.
    """
    with transaction.atomic():
        rdi = RegistrationDataImport.objects.select_related("business_area", "program").filter(id=rdi_id).first()
        if rdi is None:
            return False
        updated = (
            RegistrationDataImport.objects.filter(id=rdi_id)
            .exclude(
                status__in=(
                    RegistrationDataImport.DELETE_SCHEDULED,
                    RegistrationDataImport.DELETE_FAILED,
                    RegistrationDataImport.MERGED,
                )
            )
            .update(
                status=RegistrationDataImport.MERGE_ERROR,
                sentry_id=_capture_exception(exc),
                error_message=str(exc),
            )
        )
        if not updated:
            return False
        # .update() bypasses post_save, so the RDI list cache is invalidated by hand.
        invalidate_rdi_cache(rdi.business_area.slug, rdi.program.code)
        return True


def fetch_findings_and_merge_rdi_action(job: AsyncRetryJob) -> bool:
    from hope.apps.registration_data.tasks.fetch_findings_and_merge_rdi import FetchFindingsAndMergeRdi

    registration_data_import_id = job.config["registration_data_import_id"]
    program_id = job.config["program_id"]
    merged = False
    try:
        with locked_cache(key=f"{FETCH_FINDINGS_AND_MERGE_RDI_LOCK_PREFIX}{program_id}") as locked:
            if not locked:
                logger.info(
                    f"RDI:{registration_data_import_id} fetch_findings_and_merge_rdi skipped (program lock held)"
                )
                return True
            merged = FetchFindingsAndMergeRdi().execute(registration_data_import_id)
    except Exception as exc:  # noqa
        if not mark_merge_error_if_still_owned(registration_data_import_id, exc):
            logger.warning(
                f"RDI:{registration_data_import_id} left the merge queue mid-failure; MERGE_ERROR not written"
            )
        raise
    if merged:
        rdi_dispatcher_task(Program.objects.get(id=program_id))
    return True


def fetch_findings_and_merge_rdi(registration_data_import: RegistrationDataImport) -> None:
    registration_data_import_id = str(registration_data_import.id)
    AsyncRetryJob.queue_task(
        instance=registration_data_import,
        job_name=fetch_findings_and_merge_rdi.__name__,
        program=registration_data_import.program,
        action="hope.apps.registration_data.celery_tasks.fetch_findings_and_merge_rdi_action",
        config={
            "registration_data_import_id": registration_data_import_id,
            "program_id": str(registration_data_import.program_id),
        },
        group_key="registration_data",
        description=f"Classify Country Workspace findings and schedule merge for {registration_data_import_id}",
    )


def rdi_dispatcher_task_action(job: AsyncRetryJob) -> bool:
    from hope.apps.registration_data.tasks.rdi_merge_dispatcher import RdiMergeDispatcher

    RdiMergeDispatcher().execute(job.config["program_id"])
    return True


def remove_rdi_population_async_task(
    registration_data_import: RegistrationDataImport, *, callback_url: str, signed_token: str
) -> AsyncRetryJob | None:
    """Enqueue the retriable wipe job; returns None if a live wipe already backs the RDI."""
    return AsyncRetryJob.requeue(
        instance=registration_data_import,
        job_name=remove_rdi_population_async_task.__name__,
        program=registration_data_import.program,
        action="hope.apps.registration_data.celery_tasks.remove_rdi_population_async_task_action",
        config={
            "registration_data_import_id": str(registration_data_import.id),
            "callback_url": callback_url,
            "signed_token": signed_token,
            "program_id": str(registration_data_import.program_id),
            "on_failure_action": "hope.apps.registration_data.celery_tasks.remove_rdi_population_on_failure",
        },
        group_key="registration_data",
        description=f"Delete RDI population {registration_data_import.id}",
    )


def remove_rdi_population_async_task_action(job: AsyncRetryJob) -> None:
    """Wipe the population, then success-callback CW on success only."""
    from hope.apps.registration_data.tasks.rdi_removal_async import RdiPopulationRemoval

    RdiPopulationRemoval().execute(
        job.config["registration_data_import_id"],
        job.config["callback_url"],
        job.config["signed_token"],
        job.config["program_id"],
    )


def remove_rdi_population_on_failure(job: AsyncRetryJob, exc: Exception) -> None:
    """on_failure_action target — fires only when transient retries are exhausted (REWORK #3)."""
    from hope.apps.registration_data.tasks.rdi_removal_async import RdiPopulationRemoval

    RdiPopulationRemoval.mark_failed(job.config["registration_data_import_id"], reason=str(exc))


def notify_rdi_deleted_async_task(callback_url: str, signed_token: str, program: Program) -> None:
    AsyncRetryJob.queue_task(
        instance=program,
        job_name=notify_rdi_deleted_async_task.__name__,
        program=program,
        action="hope.apps.registration_data.celery_tasks.notify_rdi_deleted_async_task_action",
        config={
            "callback_url": callback_url,
            "signed_token": signed_token,
            "on_failure_action": "hope.apps.registration_data.celery_tasks.notify_rdi_deleted_on_failure",
        },
        group_key="registration_data",
        description="Notify Country Workspace: RDI reset succeeded",
    )


def notify_rdi_deleted_async_task_action(job: AsyncRetryJob) -> None:
    from hope.apps.registration_data.api.country_workspace import CountryWorkspaceAPI

    CountryWorkspaceAPI(api_url=job.config["callback_url"]).notify_rdi_deleted(job.config["signed_token"])


def notify_rdi_deleted_on_failure(job: AsyncRetryJob, exc: Exception) -> None:
    """on_failure_action target — retries exhausted; Country Workspace was never told the RDI is gone."""
    logger.error(
        "Country Workspace was never notified of RDI deletion (job %s, callback_url=%s): %s",
        job.pk,
        job.config.get("callback_url"),
        exc,
    )


def rdi_dispatcher_task(program: Program) -> None:
    """Advance a program's CW merge queue: process the oldest RDI still waiting to merge.

    Triggered on CW RDI completion (CompleteRDIView) and by admin retry.
    """
    if program is None:
        return
    AsyncRetryJob.queue_task(
        instance=program,
        job_name=rdi_dispatcher_task.__name__,
        program=program,
        action="hope.apps.registration_data.celery_tasks.rdi_dispatcher_task_action",
        config={"program_id": str(program.id)},
        group_key="registration_data",
        description=f"Advance Country Workspace merge queue for program {program.id}",
    )


def push_hde_individual_changes_async_task_action(job: AsyncRetryJob | PeriodicAsyncJob) -> None:
    from hope.apps.registration_data.tasks.push_hde_individual_changes import PushHdeIndividualChanges

    # Before reading the outbox: a change committed from now on may be missed here, so it has to queue its own push.
    cache.delete(HDE_PUSH_WAITING_KEY)
    PushHdeIndividualChanges().execute()


def push_hde_individual_changes_async_task() -> None:
    """Queue a push unless one is already waiting. Call it after commit, so the waiting push sees the change."""
    if not cache.add(HDE_PUSH_WAITING_KEY, True, timeout=HDE_PUSH_WAITING_TIMEOUT_SECONDS):
        return
    AsyncRetryJob.queue_task(
        job_name=push_hde_individual_changes_async_task.__name__,
        action="hope.apps.registration_data.celery_tasks.push_hde_individual_changes_async_task_action",
        config={},
        group_key="registration_data",
        description="Push individual changes to the Deduplication Engine",
    )


@app.task()
def periodic_push_hde_individual_changes_async_task() -> None:
    """Send changes left in the outbox after a push gave up."""
    PeriodicAsyncJob.queue_task(
        job_name=periodic_push_hde_individual_changes_async_task.__name__,
        action="hope.apps.registration_data.celery_tasks.push_hde_individual_changes_async_task_action",
        group_key="registration_data",
        description="Push individual changes left in the outbox to the Deduplication Engine",
    )
