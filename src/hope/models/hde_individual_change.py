from django.db import models
from django.db.models.expressions import Func


class ClockMicroseconds(Func):
    """Microseconds since 1970 by the database clock, read at the moment the row is inserted."""

    template = "(EXTRACT(EPOCH FROM clock_timestamp()) * 1000000)::bigint"
    output_field = models.BigIntegerField()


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
    version = models.BigIntegerField(
        db_default=ClockMicroseconds(),
        editable=False,
        help_text="HDE ignores a change with a lower version than the last one it applied to the individual.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = "registration_data"
        ordering = ("id",)

    def __str__(self) -> str:
        return f"{self.operation} {self.country_workspace_id}"
