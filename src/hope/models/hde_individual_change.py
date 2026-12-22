from django.db import models


class HdeIndividualChange(models.Model):
    """Outbox of individual changes waiting to be pushed to the Deduplication Engine (HDE).

    Rows are written in the same transaction as the change itself and deleted once pushed.
    The table is append-only, so writers never wait for a push in progress.
    """

    UPSERT = "upsert"
    DELETE = "delete"
    OPERATION_CHOICES = ((UPSERT, "Upsert"), (DELETE, "Delete"))

    program = models.ForeignKey("program.Program", on_delete=models.CASCADE, related_name="+")
    country_workspace_id = models.CharField(
        max_length=150, help_text="Kept here because the individual may be already deleted when the change is pushed."
    )
    operation = models.CharField(max_length=10, choices=OPERATION_CHOICES)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = "registration_data"
        ordering = ("id",)

    def __str__(self) -> str:
        return f"{self.operation} {self.country_workspace_id}"
