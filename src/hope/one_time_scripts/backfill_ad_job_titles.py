# Replace the job titles copied from user records with the titles Active Directory holds today.
#
# Payment migrations `copy_actor_from_user_record` (approvals, acceptance process senders) and
# `copy_closed_by_from_user_record` (Payment Plan closer) copied name + job title from the user record into the
# actor snapshot columns and marked them USER_RECORD. This script replaces the job title on every USER_RECORD row
# with the one AD holds now and marks it AD. That also covers rows where the AD lookup failed at the moment of the
# action, so run it once, right after the deploy that adds the snapshot columns.
#
# Run: exec into the backend container, start `./manage.py shell_plus`, paste this whole file, then call
# `backfill_ad_job_titles()`. Needs AZURE_CLIENT_ID / AZURE_CLIENT_SECRET. Calling it again after fixing the cause
# of a failed lookup touches only the rows still marked USER_RECORD.
#
# Output: users with the AD title applied (title and row count), users AD holds no title for, users AD does not
# know, users whose lookup failed, and a summary line with the counts. Users outside the first list keep their
# USER_RECORD rows unchanged.

from django.http import Http404

from hope.apps.account.actor_snapshot import JobTitleSource, fetch_ad_job_title
from hope.apps.account.microsoft_graph import MicrosoftGraphAPI
from hope.models import Approval, ApprovalProcess, PaymentPlan, User

# (manager, actor field)
TARGETS = (
    (Approval.objects, "created_by"),
    (ApprovalProcess.objects, "sent_for_approval_by"),
    (ApprovalProcess.objects, "sent_for_authorization_by"),
    (ApprovalProcess.objects, "sent_for_finance_release_by"),
    (PaymentPlan.all_objects, "closed_by"),
)


def pending_rows(manager, field):
    return manager.filter(**{f"{field}_job_title_source": JobTitleSource.USER_RECORD})


def backfill_ad_job_titles():
    user_ids = set()
    for manager, field in TARGETS:
        user_ids |= set(pending_rows(manager, field).order_by().values_list(f"{field}_id", flat=True).distinct())
    ms_graph = MicrosoftGraphAPI()
    updated_users = []
    no_title = []
    not_found = []
    failed = []
    for user in User.objects.filter(pk__in=user_ids).order_by("email"):
        try:
            job_title = fetch_ad_job_title(ms_graph, user)
        except Http404:
            not_found.append(user.email)
            continue
        except Exception as error:  # noqa: BLE001 - one user must not stop the run
            failed.append(f"{user.email}: {error}")
            continue
        if not job_title:
            no_title.append(user.email)
            continue
        rows = sum(
            pending_rows(manager, field)
            .filter(**{field: user})
            .update(**{f"{field}_job_title": job_title, f"{field}_job_title_source": JobTitleSource.AD})
            for manager, field in TARGETS
        )
        updated_users.append(f"{user.email}: {job_title!r} on {rows} rows")
    print("users with AD title applied:")
    print("\n".join(updated_users))
    print("\nusers with no title in AD (left as USER_RECORD):")
    print("\n".join(no_title))
    print("\nusers not found in AD (left as USER_RECORD):")
    print("\n".join(not_found))
    print("\nusers whose lookup failed (left as USER_RECORD, re-run):")
    print("\n".join(failed))
    print("\n-----------------------------------------------")
    total = len(updated_users) + len(no_title) + len(not_found) + len(failed)
    print(
        f"\nusers: {total}, AD title applied: {len(updated_users)}, no title in AD: {len(no_title)}, "
        f"not found in AD: {len(not_found)}, failed: {len(failed)}"
    )
