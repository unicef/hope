from collections.abc import Sequence

from django.contrib.contenttypes.models import ContentType
from django.contrib.postgres.fields import ArrayField
from django.core.cache import cache
from django.db import models
from django.db.models import QuerySet

from hope.apps.core.upload_paths import upload_path
from hope.models.account_type import AccountType
from hope.models.async_job import AsyncJob
from hope.models.document_type import DocumentType
from hope.models.program import Program
from hope.models.utils import LongNameIndex, TimeStampedModel


class UniversalUpdate(
    TimeStampedModel,
):
    individual_fields = ArrayField(
        base_field=models.CharField(max_length=255),
        default=list,
        help_text="Selected Individual Fields which can be updated",
    )
    individual_flex_fields_fields = ArrayField(
        base_field=models.CharField(max_length=255),
        default=list,
        help_text="Selected Individual Flex Fields which can be updated",
    )
    household_fields = ArrayField(
        base_field=models.CharField(max_length=255),
        default=list,
        help_text="Selected Household Fields which can be updated",
    )
    household_flex_fields_fields = ArrayField(
        base_field=models.CharField(max_length=255),
        default=list,
        help_text="Selected Household Flex Fields which can be updated",
    )
    document_types = models.ManyToManyField(
        DocumentType,
        blank=True,
        help_text="Selected Document Types of which Documents can be updated",
    )
    account_types = models.ManyToManyField(
        AccountType,
        blank=True,
        help_text="Selected Account Types of which Wallets data can be updated",
    )
    template_file = models.FileField(
        upload_to=upload_path,
        max_length=255,
        blank=True,
        null=True,
        help_text="Generated Template XLSX File, contains columns for data to be updated. "
        "Contains also rows for unicef_ids to be updated",
    )
    update_file = models.FileField(
        upload_to=upload_path,
        max_length=255,
        blank=True,
        null=True,
        help_text="Uploaded File, contains data to be updated. After clicking a button to update, data will be updated",
    )

    program = models.ForeignKey(Program, on_delete=models.CASCADE)
    backup_snapshot = models.FileField(
        upload_to=upload_path,
        max_length=255,
        blank=True,
        null=True,
        help_text="Backup Snapshot File, contains data before update. File updated on each start of update process.",
    )
    saved_logs = models.TextField(
        blank=True,
        null=True,
        default="",
        help_text="Logs of the update process, saved in db",
    )
    unicef_ids = models.TextField(
        blank=True,
        null=True,
        help_text="Unicef IDs used only to generate template file",
    )

    class Meta:
        app_label = "universal_update_script"
        permissions = [
            ("can_run_universal_update", "Can run universal update"),
            (
                "can_generate_universal_update_template",
                "Can generate universal update template",
            ),
        ]
        ordering = ("id",)
        indexes = [
            LongNameIndex(fields=["created_at"], name="universal_update_script_universalupdate_created_at_827043a2"),
            LongNameIndex(fields=["updated_at"], name="universal_update_script_universalupdate_updated_at_fc896500"),
        ]

    @property
    def logs(self) -> str:
        cached = cache.get(f"{self.id}_logs")
        if cached:
            return cached
        return self.saved_logs or ""

    def save_logs(self, log: str) -> None:
        self.saved_logs = (self.saved_logs or "") + f"{log}\n"
        cache.set(f"{self.id}_logs", self.saved_logs)
        self.save()

    def save_log_lines(self, lines: Sequence[str]) -> None:
        if not lines:
            return
        self.saved_logs = (self.saved_logs or "") + "".join(f"{line}\n" for line in lines)
        cache.set(f"{self.id}_logs", self.saved_logs)
        self.save(update_fields=["saved_logs"])

    def clear_logs(self) -> None:
        self.saved_logs = ""
        cache.delete(f"{self.id}_logs")
        self.save()

    @property
    def async_jobs(self) -> QuerySet[AsyncJob]:
        if self.pk is None:
            return AsyncJob.objects.none()

        content_type = ContentType.objects.get_for_model(self, for_concrete_model=False)
        return AsyncJob.objects.filter(
            content_type=content_type,
            object_id=str(self.pk),
        )
