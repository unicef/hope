import traceback

from celery.exceptions import SoftTimeLimitExceeded
from django.core.cache import cache
from django.core.files.base import ContentFile

from hope.apps.universal_update_script.universal_individual_update_service.create_backup_snapshot import (
    create_and_save_snapshot_chunked,
)
from hope.apps.universal_update_script.universal_individual_update_service.universal_individual_update_service import (
    UniversalIndividualUpdateService,
)
from hope.models import AsyncJob, UniversalUpdate

SOFT_TIME_LIMIT = 30 * 60
HARD_TIME_LIMIT = 35 * 60

RESULT_LOCKED = "locked"
RESULT_SUCCESS = "success"
RESULT_FAILED = "failed"


RUN_UNIVERSAL_UPDATE_LOCK_PREFIX = "lock:run_universal_individual_update_async_task:"
GENERATE_UNIVERSAL_UPDATE_TEMPLATE_LOCK_PREFIX = "lock:generate_universal_individual_update_template_async_task:"


def run_universal_individual_update_async_task_action(job: AsyncJob) -> str:
    universal_update_id = job.config["universal_update_id"]
    universal_update = UniversalUpdate.objects.get(id=universal_update_id)
    lock_id = f"{RUN_UNIVERSAL_UPDATE_LOCK_PREFIX}{universal_update_id}"
    lock = cache.lock(lock_id, timeout=HARD_TIME_LIMIT)
    if not lock.acquire(blocking=False):  # pragma: no cover
        return RESULT_LOCKED
    try:
        universal_update.clear_logs()
        engine = UniversalIndividualUpdateService(
            universal_update,
            ignore_empty_values=True,
            deduplicate_es=True,
            deduplicate_documents=True,
        )
        universal_update.save_logs("Validation started")
        errors = engine.validate_workbook()
        if errors:
            universal_update.save_log_lines(["Validation failed", *errors])
            return RESULT_FAILED
        universal_update.save_logs("Validation successful")
        universal_update.save_logs("Creating backup snapshot was started")
        create_and_save_snapshot_chunked(universal_update)
        universal_update.save_logs("Update was started")
        engine.execute(skip_validation=True)
        return RESULT_SUCCESS
    except SoftTimeLimitExceeded:  # pragma: no cover
        universal_update.save_logs("Task time limit exceeded")
        return RESULT_FAILED
    except Exception:
        error_message = (
            f"Unexpected error occurred in run_universal_update for UniversalUpdate"
            f" {universal_update_id}\n{traceback.format_exc()}"
        )
        universal_update.save_logs(error_message)
        raise
    finally:
        lock.release()


def run_universal_individual_update_async_task(universal_update_id: str) -> None:
    universal_update = UniversalUpdate.objects.get(id=universal_update_id)
    AsyncJob.queue_task(
        instance=universal_update,
        job_name=run_universal_individual_update_async_task.__name__,
        action="hope.apps.universal_update_script.celery_tasks.run_universal_individual_update_async_task_action",
        config={"universal_update_id": universal_update_id},
        group_key="universal_update_script",
        description=f"Run universal individual update {universal_update_id}",
    )


def generate_universal_individual_update_template_async_task_action(job: AsyncJob) -> str:
    universal_update_id = job.config["universal_update_id"]
    universal_update = UniversalUpdate.objects.get(id=universal_update_id)
    lock_id = f"{GENERATE_UNIVERSAL_UPDATE_TEMPLATE_LOCK_PREFIX}{universal_update_id}"
    lock = cache.lock(lock_id, timeout=HARD_TIME_LIMIT)
    if not lock.acquire(blocking=False):  # pragma: no cover
        return RESULT_LOCKED
    try:
        universal_update.clear_logs()
        universal_update.save_logs("Update was started")
        engine = UniversalIndividualUpdateService(universal_update)
        template_file = engine.generate_xlsx_template()
        content = template_file.getvalue()
        universal_update.template_file.save("template.xlsx", ContentFile(content))
        universal_update.save()
        universal_update.save_logs("Finished Generating Template")
        return RESULT_SUCCESS
    except SoftTimeLimitExceeded:  # pragma: no cover
        universal_update.save_logs("Task time limit exceeded")
        return RESULT_FAILED
    except Exception:
        error_message = (
            f"Unexpected error occurred in run_universal_update for UniversalUpdate"
            f" {universal_update_id}\n{traceback.format_exc()}"
        )
        universal_update.save_logs(error_message)
        raise
    finally:
        lock.release()


def generate_universal_individual_update_template_async_task(universal_update_id: str) -> None:
    universal_update = UniversalUpdate.objects.get(id=universal_update_id)
    AsyncJob.queue_task(
        instance=universal_update,
        job_name=generate_universal_individual_update_template_async_task.__name__,
        action="hope.apps.universal_update_script.celery_tasks.generate_universal_individual_update_template_async_task_action",
        config={"universal_update_id": universal_update_id},
        group_key="universal_update_script",
        description=f"Generate universal individual update template {universal_update_id}",
    )
