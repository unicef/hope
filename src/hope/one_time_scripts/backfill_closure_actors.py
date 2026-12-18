# Fill in who sent old Payment Plans and Follow-Up Instructions for closure, from the activity log.
#
# Payment migration 0096 adds the `sent_for_closure_*` columns to ApprovalProcess empty. The activity log holds the
# user and the time of every "Set Ready for Closure" click, so the plans sent for closure before that deploy can be
# completed from it.
#
# Name and job title are the ones Active Directory / the user record hold today, not those from the day of the action.
#
# Run once, after payment migration 0096: exec into the backend container, start `./manage.py shell_plus`, paste this
# whole file, then call:
#   backfill_sent_for_closure()               prints what would change, with the names and job titles it would save
#   backfill_sent_for_closure(dry_run=False)  saves it
# Only empty rows are touched, so calling it again is safe. Needs AZURE_CLIENT_ID / AZURE_CLIENT_SECRET for the titles.

from functools import cache

from hope.apps.account.actor_snapshot import build_actor_snapshot
from hope.models import ApprovalProcess, FollowUpInstruction, LogEntry, PaymentPlan

SENT_FOR_CLOSURE_STATUSES = ("READY_FOR_CLOSURE", "CLOSED")

snapshot_of = cache(build_actor_snapshot)


def newest_status_change(object_ids, **status):
    return (
        LogEntry.objects.filter(object_id__in=object_ids, **{f"changes__status__{k}": v for k, v in status.items()})
        .select_related("user")
        .order_by("-timestamp")
        .first()
    )


def backfill_sent_for_closure(dry_run=True):
    filled, no_process, no_log_entry, no_user = [], [], [], []
    for owner_field, owner_model in (("payment_plan", PaymentPlan), ("follow_up_instruction", FollowUpInstruction)):
        owners = owner_model.objects.filter(payment_lists__status__in=SENT_FOR_CLOSURE_STATUSES).distinct()
        for owner in owners.iterator():
            process = ApprovalProcess.objects.filter(**{owner_field: owner}).order_by("-created_at").first()
            if process is None:
                no_process.append(f"{owner_field} {owner.pk}")
                continue
            if process.sent_for_closure_date:
                continue
            object_ids = [owner.pk, *owner.payment_lists.values_list("pk", flat=True)]
            entry = newest_status_change(object_ids, to="READY_FOR_CLOSURE")
            if entry is None and owner_model is FollowUpInstruction:
                # Closing an instruction used to send and close its payment lists in one click, logged as one change.
                entry = newest_status_change(object_ids, **{"from": "FINISHED", "to": "CLOSED"})
            if entry is None:
                no_log_entry.append(f"{owner_field} {owner.pk}")
                continue
            if entry.user is None:
                no_user.append(f"{owner_field} {owner.pk}")
                continue
            snapshot = snapshot_of(entry.user)
            if not dry_run:
                ApprovalProcess.objects.filter(pk=process.pk, sent_for_closure_date__isnull=True).update(
                    sent_for_closure_by=entry.user,
                    sent_for_closure_date=entry.timestamp,
                    **snapshot.as_model_fields("sent_for_closure_by"),
                )
            filled.append(
                f"{owner_field} {owner.pk}: {entry.user.email}, {snapshot.name} "
                f"({snapshot.job_title or 'no job title'}, {snapshot.job_title_source}) {entry.timestamp:%Y-%m-%d}"
            )
    print_report(dry_run, filled, no_process, no_log_entry, no_user)


def print_report(dry_run, filled, no_process, no_log_entry, no_user):
    print(f"sent for closure: {'would fill' if dry_run else 'filled'}")
    print("\n".join(filled))
    print("\nno approval process (nothing to fill):")
    print("\n".join(no_process))
    print("\nno matching activity log entry (left empty):")
    print("\n".join(no_log_entry))
    print("\nactivity log entry without a user (left empty):")
    print("\n".join(no_user))
    print(
        f"\nsent for closure: {len(filled)} filled, {len(no_process)} without an approval process, "
        f"{len(no_log_entry)} without a log entry, {len(no_user)} without a user"
    )
    if dry_run:
        print("DRY RUN, nothing was saved")
