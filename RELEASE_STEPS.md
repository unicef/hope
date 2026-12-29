# Release steps

Manual steps a deploy needs. Add yours as the first line under `## Unreleased`:
`- **pre-deploy** @owner #PR: what to do, on which environments, how long, safe to rerun?`
Guide: https://unicef.github.io/hope/guide-dev/release-steps/

## Unreleased

- **pre-deploy** @Jeeziorny #6675: On all environments, check that no program in a Country Workspace only business area uses collision detection. Run in the HOPE Django shell: `from hope.models import Program; print(list(Program.all_objects.filter(business_area__ingest_source="COUNTRY_WORKSPACE_ONLY").exclude(collision_detector="hope.apps.program.collision_detectors.NoopCollisionDetector").values_list("business_area__slug", "code", "name", "status", "is_removed")) or "OK")`. Expected: `OK`. If it lists programs, don't deploy until their collision detector is set to `NoopCollisionDetector` in Django admin → Programs, or the Deduplication Engine will keep outdated people (~2 min, read-only, safe to rerun).
- **pre-deploy** @Jeeziorny #6675: On all environments, start HDE's `stream-listener`, then run this in the HOPE backend: `python -c 'import sys, kombu; q = kombu.Connection(sys.argv[1], connect_timeout=10).channel().queue_declare("hope-dedup-engine:biographic_changes", passive=True); print("READY" if q.consumer_count else "NOT READY")' '<url>'`. Set `DEDUPLICATION_ENGINE_BROKER_URL` to that `<url>` only if it prints `READY`. On `NOT READY` or any error leave it empty, or changes may be lost: `NOT_FOUND` or `NOT READY` means the listener isn't running, anything else a wrong URL or missing access (~5 min, safe to rerun).

## 4.25.0
- **pre-deploy** @pkujawa #6503: Before the Payment Plan Groups release, run `check_payment_plan_groups_before_release` from this PR on production (optionally `--business-area <slug>`) and have country offices fix every group listed as blocking, since the payment migrations refuse to run while any remain; review the rest, which the migrations change. Read-only (duration not measured, safe to rerun).

## 4.24.0
- **post-deploy** @nerjan #6639: Paste `backfill_ad_job_titles.py` from this PR into `manage.py shell_plus` and call `backfill_ad_job_titles()` on all environments, after payment migrations 0085 and 0086 have run. Replaces job titles copied from user records with the ones in Active Directory; needs `AZURE_CLIENT_ID` / `AZURE_CLIENT_SECRET` (about one AD request per user, duration not measured, safe to rerun).
