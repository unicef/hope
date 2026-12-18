from typing import Any

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from hope.models.account import Account


def account_attachment_path(instance: "AccountAttachment", filename: str) -> str:
    individual = instance.account.individual
    program = individual.program
    return (
        f"{program.start_date.year}/ba/{individual.business_area_id}/programs/{program.pk}"
        f"/individuals/{individual.pk}/accounts/{instance.account_id}/{filename}"
    )


class AccountAttachment(models.Model):
    FILE_LIMIT = 10  # max 10 files per Account
    FILE_SIZE_LIMIT = 10 * 1024 * 1024  # 10 MB

    account = models.ForeignKey(Account, on_delete=models.CASCADE, related_name="attachments")
    title = models.CharField(max_length=255, blank=True, default="")
    file = models.FileField(max_length=500, upload_to=account_attachment_path)
    extra = models.BooleanField(
        default=False,
        help_text="Supporting file for people to review. Automated checks skip it, as it is not the account number.",
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta:
        app_label = "payment"
        ordering = ["uploaded_at"]

    def __str__(self) -> str:
        return self.title or self.file.name or ""

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.clean()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        super().clean()
        # Size is checked on every save: the file stays editable in the admin, so an update can
        # replace a small file with an oversized one.
        if self.file and self.file.size > self.FILE_SIZE_LIMIT:
            raise ValidationError(f"File size must be ≤ {self.FILE_SIZE_LIMIT // (1024 * 1024)}MB.")
        # The count is about what gets added, so updating a row at the limit must stay possible.
        if (
            self._state.adding
            and self.account_id
            and AccountAttachment.objects.filter(account_id=self.account_id).count() >= self.FILE_LIMIT
        ):
            raise ValidationError(f"Account already has the maximum of {self.FILE_LIMIT} attachments.")
