# Fill in who sent old Payment Plans and Follow-Up Instructions for closure, and who closed them, from the activity log.
#
# Payment migration 0096 adds the `sent_for_closure_*` columns to ApprovalProcess empty. The activity log holds the
# user and the time of every "Set Ready for Closure" click, so the plans sent for closure before that deploy can be
# completed from it. Plans closed before `closed_by` existed have no closer either; the log has that user as well.
#
# Name and job title are the ones Active Directory / the user record hold today, not those from the day of the action.
#
# Run once, after payment migration 0096: exec into the backend container, start `./manage.py shell_plus`, paste this
# whole file, then call:
#   backfill_sent_for_closure()               prints what would change
#   backfill_sent_for_closure(dry_run=False)  saves it
#   backfill_closed_by()                      prints what would change
#   backfill_closed_by(dry_run=False)         saves it
# Only empty rows are touched, so calling it again is safe. Needs AZURE_CLIENT_ID / AZURE_CLIENT_SECRET for the titles.

from functools import cache

from hope.apps.account.actor_snapshot import build_actor_snapshot
from hope.models import ApprovalProcess, FollowUpInstruction, LogEntry, PaymentList, PaymentPlan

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
    filled, no_log_entry, no_user = [], [], []
    for owner_field, owner_model in (("payment_plan", PaymentPlan), ("follow_up_instruction", FollowUpInstruction)):
        owners = owner_model.objects.filter(payment_lists__status__in=SENT_FOR_CLOSURE_STATUSES).distinct()
        for owner in owners.iterator():
            process = ApprovalProcess.objects.filter(**{owner_field: owner}).order_by("-created_at").first()
            if process is None or process.sent_for_closure_date:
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
            if not dry_run:
                ApprovalProcess.objects.filter(pk=process.pk).update(
                    sent_for_closure_by=entry.user,
                    sent_for_closure_date=entry.timestamp,
                    **snapshot_of(entry.user).as_model_fields("sent_for_closure_by"),
                )
            filled.append(f"{owner_field} {owner.pk}: {entry.user.email} {entry.timestamp:%Y-%m-%d}")
    print_report("sent for closure", dry_run, filled, no_log_entry, no_user)


def backfill_closed_by(dry_run=True):
    filled, no_log_entry, no_user = [], [], []
    for model in (PaymentList, PaymentPlan, FollowUpInstruction):
        closed = {"payment_lists__status": "CLOSED"} if model is FollowUpInstruction else {"status": "CLOSED"}
        for record in model.objects.filter(closed_by__isnull=True, **closed).distinct().iterator():
            object_ids = [record.pk]
            if model is not PaymentList:
                object_ids += record.payment_lists.values_list("pk", flat=True)
            entry = newest_status_change(object_ids, to="CLOSED")
            if entry is None:
                no_log_entry.append(f"{model.__name__} {record.pk}")
                continue
            if entry.user is None:
                no_user.append(f"{model.__name__} {record.pk}")
                continue
            if not dry_run:
                model.objects.filter(pk=record.pk).update(
                    closed_by=entry.user, **snapshot_of(entry.user).as_model_fields("closed_by")
                )
            filled.append(f"{model.__name__} {record.pk}: {entry.user.email} {entry.timestamp:%Y-%m-%d}")
    print_report("closed by", dry_run, filled, no_log_entry, no_user)


def print_report(title, dry_run, filled, no_log_entry, no_user):
    print(f"{title}: {'would fill' if dry_run else 'filled'}")
    print("\n".join(filled))
    print("\nno matching activity log entry (left empty):")
    print("\n".join(no_log_entry))
    print("\nactivity log entry without a user (left empty):")
    print("\n".join(no_user))
    print(f"\n{title}: {len(filled)} filled, {len(no_log_entry)} without a log entry, {len(no_user)} without a user")
    if dry_run:
        print("DRY RUN, nothing was saved")
