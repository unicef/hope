# Release steps

Manual steps a deploy needs. Add yours as the first line under `## Unreleased`:
`- **pre-deploy** @owner #PR: what to do, on which environments, how long, safe to rerun?`
Guide: https://unicef.github.io/hope/guide-dev/release-steps/

## Unreleased

## 4.24.0
- **post-deploy** @nerjan #6639: Paste `backfill_ad_job_titles.py` from this PR into `manage.py shell_plus` and call `backfill_ad_job_titles()` on all environments, after payment migrations 0085 and 0086 have run. Replaces job titles copied from user records with the ones in Active Directory; needs `AZURE_CLIENT_ID` / `AZURE_CLIENT_SECRET` (about one AD request per user, duration not measured, safe to rerun).
