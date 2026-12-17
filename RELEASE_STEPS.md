# Release steps

Manual steps a deploy needs. Add yours as the first line under `## Unreleased`:
`- **pre-deploy** @owner #PR: what to do, on which environments, how long, safe to rerun?`
Guide: https://unicef.github.io/hope/guide-dev/release-steps/

## Unreleased
- **post-deploy** @nerjan #6660: Paste `backfill_closure_actors.py` from this PR into `manage.py shell_plus` on all environments, after payment migration 0096 has run. Call `backfill_sent_for_closure()` and `backfill_closed_by()` to see the changes, then both with `dry_run=False` to save them. Fills who sent and who closed old Payment Plans and Follow-Up Instructions from the activity log; needs `AZURE_CLIENT_ID` / `AZURE_CLIENT_SECRET` (about one AD request per user, duration not measured, safe to rerun).

## 4.25.0
- **pre-deploy** @pkujawa #6503: Before the Payment Plan Groups release, run `check_payment_plan_groups_before_release` from this PR on production (optionally `--business-area <slug>`) and have country offices fix every group listed as blocking, since the payment migrations refuse to run while any remain; review the rest, which the migrations change. Read-only (duration not measured, safe to rerun).

## 4.24.0
- **post-deploy** @nerjan #6639: Paste `backfill_ad_job_titles.py` from this PR into `manage.py shell_plus` and call `backfill_ad_job_titles()` on all environments, after payment migrations 0085 and 0086 have run. Replaces job titles copied from user records with the ones in Active Directory; needs `AZURE_CLIENT_ID` / `AZURE_CLIENT_SECRET` (about one AD request per user, duration not measured, safe to rerun).
