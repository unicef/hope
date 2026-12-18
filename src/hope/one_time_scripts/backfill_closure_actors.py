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
#   result = backfill_sent_for_closure()               saves nothing, looks up the names and job titles it would save
#   result = backfill_sent_for_closure(dry_run=False)  saves it
# Printed: the counts and one line per sender with the name and job title that go in. The rows are in the returned
# dict, under "filled", "no_process", "no_log_entry" and "no_user", e.g. result["filled"][0]. To keep them:
#   save_result(result)                         writes temp/backfill_sent_for_closure.json
# Only empty rows are touched, so calling it again is safe. Needs AZURE_CLIENT_ID / AZURE_CLIENT_SECRET for the titles.

from collections import Counter
from functools import cache
import json
from pathlib import Path

from hope.apps.account.actor_snapshot import build_actor_snapshot
from hope.models import ApprovalProcess, FollowUpInstruction, LogEntry, PaymentPlan

SENT_FOR_CLOSURE_STATUSES = ("READY_FOR_CLOSURE", "CLOSED")
SECTIONS = {
    "filled": "filled",
    "no_process": "no approval process (nothing to fill)",
    "no_log_entry": "no matching activity log entry (left empty)",
    "no_user": "activity log entry without a user (left empty)",
}

snapshot_of = cache(build_actor_snapshot)


def newest_status_change(object_ids, **status):
    return (
        LogEntry.objects.filter(object_id__in=object_ids, **{f"changes__status__{k}": v for k, v in status.items()})
        .select_related("user")
        .order_by("-timestamp")
        .first()
    )


def backfill_sent_for_closure(dry_run=True):
    result = {"filled": [], "no_process": [], "no_log_entry": [], "no_user": []}
    for owner_field, owner_model in (("payment_plan", PaymentPlan), ("follow_up_instruction", FollowUpInstruction)):
        owners = owner_model.objects.filter(payment_lists__status__in=SENT_FOR_CLOSURE_STATUSES).distinct()
        for owner in owners.iterator():
            row = {"owner": owner_field, "id": str(owner.pk), "unicef_id": owner.unicef_id}
            process = ApprovalProcess.objects.filter(**{owner_field: owner}).order_by("-created_at").first()
            if process is None:
                result["no_process"].append(row)
                continue
            if process.sent_for_closure_date:
                continue
            object_ids = [owner.pk, *owner.payment_lists.values_list("pk", flat=True)]
            entry = newest_status_change(object_ids, to="READY_FOR_CLOSURE")
            if entry is None and owner_model is FollowUpInstruction:
                # Closing an instruction used to send and close its payment lists in one click, logged as one change.
                entry = newest_status_change(object_ids, **{"from": "FINISHED", "to": "CLOSED"})
            if entry is None:
                result["no_log_entry"].append(row)
                continue
            if entry.user is None:
                result["no_user"].append(row | {"log_entry_id": entry.pk})
                continue
            snapshot = snapshot_of(entry.user)
            if not dry_run:
                ApprovalProcess.objects.filter(pk=process.pk, sent_for_closure_date__isnull=True).update(
                    sent_for_closure_by=entry.user,
                    sent_for_closure_date=entry.timestamp,
                    **snapshot.as_model_fields("sent_for_closure_by"),
                )
            result["filled"].append(
                row
                | {
                    "email": entry.user.email,
                    "name": snapshot.name,
                    "job_title": snapshot.job_title,
                    "job_title_source": str(snapshot.job_title_source),
                    "date": entry.timestamp,
                    "log_entry_id": entry.pk,
                }
            )
    print_report(dry_run, result)
    return result


def print_report(dry_run, result):
    print("sent for closure, DRY RUN, nothing was saved" if dry_run else "sent for closure, saved")
    for key, title in SECTIONS.items():
        per_owner = Counter(row["owner"] for row in result[key])
        print(
            f"{title}: {len(result[key])} ({per_owner['payment_plan']} payment plans, "
            f"{per_owner['follow_up_instruction']} follow-up instructions)"
        )
    print("\nsenders:")
    senders = Counter(
        f"{row['email']}, {row['name']} ({row['job_title'] or 'no job title'}, {row['job_title_source']})"
        for row in result["filled"]
    )
    for sender, count in senders.most_common():
        print(f"{sender}: {count}")


def save_result(result, path="temp/backfill_sent_for_closure.json"):
    file = Path(path)
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps(result, indent=2, default=str))
    print(f"saved to {file.resolve()}")
