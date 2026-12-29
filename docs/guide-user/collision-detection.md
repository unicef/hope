---
title: Collision Detection
tags:
  - Registration
  - Population Management
  - Programme Management
---

# Collision Detection

Sources:
[`collision_detectors.py`](https://github.com/unicef/hope/blob/develop/src/hope/apps/program/collision_detectors.py),
[`rdi_merge.py`](https://github.com/unicef/hope/blob/develop/src/hope/apps/registration_data/tasks/rdi_merge.py)

Collision detection keeps one household record per real household when registration data
contains a household that already exists in the programme population. HOPE matches the
incoming household against existing households by **identification key**. When the keys
match, HOPE updates the existing household instead of creating a duplicate.

This page is for programme managers and registration staff. A HOPE administrator enables
the detector separately for each programme; see
[Collision Detection Configuration](../guide-adm/collision-detection.md).

## How HOPE matches households

- Matching is scoped to a single programme. A household in another programme never collides
  with the incoming record.
- The match uses the household **identification key**: the ID the household has in the
  registration system it comes from, for example a social registry household number or a
  family card number. HOPE compares the key on the incoming household with the keys of
  households already in the programme population.
- A household without an identification key never collides. The ingestion API rejects an
  empty key; leave the field out or send `null` when there is no key.
- Individual members also carry an identification key, for example a national ID number or
  the person's ID in the source registration system. HOPE uses it to decide which members
  the incoming household keeps, adds, or removes during a merge.
- Within a programme, an identification key must be unique among merged, non-removed
  households. HOPE enforces this with a database constraint.

The identification key can arrive through the registration import. The ingestion API accepts
it as the `identification_key` field. XLSX imports use the `identification_key_h_c` and
`identification_key_i_c` columns, and people rows accept a `pp_identification_key` column.
The key can also be edited through grievance data changes when the change is approved.

The label shown for the individual identification key is configurable per programme. See
[Identification Key](population.md#identification-key).

## When HOPE resolves a collision

Collision detection runs when a registration data import (RDI) is merged into the
population, whatever the source of the import. The upload itself never changes an existing
household: the incoming household and its members are stored as pending records, and the
full merge described below runs when the import is merged.

| Entry path | When the import is merged |
|---|---|
| XLSX or Kobo import | When a user merges the import |
| Ingestion API nested upload | When a user merges the import; it waits in review until then |
| Country Workspace push | Automatically after the push is completed; the imports of a programme are merged one at a time, oldest first |

## What happens during a full merge

When a collision is resolved during the RDI merge, HOPE treats the existing household as the
destination and the incoming household as the source:

1. The existing household keeps its HOPE identifiers, including its `unicef_id`.
2. Members present in both households are matched by their individual identification key.
   The incoming data updates the existing member. Documents, identities, and accounts from
   the incoming member replace those on the existing member.
3. Members that exist only in the incoming household are moved into the existing household.
4. Members that exist only in the existing household are **withdrawn, not deleted**. See
   [What happens to removed members](#what-happens-to-removed-members).
5. The head of household and the primary and alternate collector roles are rebuilt from the
   incoming household. A collector does not have to be a member of the household. A matched
   member who is also a collector for another household in the same import keeps that role.
6. The incoming household's data replaces the existing household's data. When a value is
   missing from the incoming household, for example an admin area or GPS coordinates, the
   existing household keeps its own. The import also never changes the
   fields HOPE manages itself: identifiers, programme, registration import, merge status,
   withdrawal, first registration date, cash received totals, and Kobo submission data.
   Members keep their withdrawal, registration dates, duplicate and deduplication results,
   and sanction list flags in the same way.
7. When the incoming household or member carries a different country workspace id or
   originating id, the existing record takes the new values and keeps the previous ones in
   its internal data under `collision_replaced_ids`, one entry per collision.
8. The incoming household record is deleted. The existing household remains.
9. The registration data import that contained the incoming household is linked to the
   existing household as an **extra RDI**.
10. HOPE recalculates the household's population counters after the merge.

If any member of either household has no identification key, HOPE cannot complete the merge
and stops with an error. See [Troubleshooting](#troubleshooting).

## What happens to removed members

A member removed by a collision is not deleted:

- The individual remains in the programme population with the same identifiers.
- The individual is marked as withdrawn.
- The relationship is set to **Removed by collision** and the household roles are removed.
- The individual's documents are invalidated and accounts are deactivated.
- The previous relationship, the previous household roles, and whether the individual was
  head of household are kept in the individual's internal data under
  `removed_by_collision_detector`.

This preserves the audit trail of what the member was before the merge.

If a later collision brings the member back, because the incoming household contains the
same individual identification key again, HOPE restores the member: the audit entry is
removed, the relationship, roles, documents, identities, and accounts come from the incoming
data, and the withdrawal is lifted when it was the collision that withdrew the member. A
withdrawal made before the collision stays in place.

## What collision detection does not do

- It is not deduplication. Collision detection uses an exact identification key match, while
  deduplication scores individuals for similarity. Members of colliding households are
  excluded from deduplication because the collision already identifies the household.
- It does not merge records across programmes.
- It does not merge existing records retroactively. Enabling the detector affects subsequent
  imports and merges only.

## Troubleshooting

| Symptom | Likely cause | What to do |
|---|---|---|
| Two households with the same key remain in the population | The detector is set to the no-op detector for the programme | Ask an administrator to enable the identification key detector; see [Collision Detection Configuration](../guide-adm/collision-detection.md) |
| No collision is detected for an incoming household | The incoming household has no identification key, or its key differs from the existing household | Check the key in the import file or API payload |
| No collision is detected | The household belongs to a different programme | Confirm the programme on both records |
| The merge stops with `Cannot merge households with individuals with no identification key` | At least one member in either household has no individual identification key | Populate the missing individual keys, then run the merge again |
| Members pushed through the API are not in the existing household | The import has not been merged yet: a nested upload waits in review until a user merges it, and a Country Workspace import is merged automatically but the programme's merge queue stops while an earlier import is in error | Merge the import, or ask an administrator to retry or reset the import that is in error |

## Next steps

- [Collision Detection Configuration](../guide-adm/collision-detection.md) -- enable the
  detector for a programme and review its settings.
- [Identification Key](population.md#identification-key) -- where the key appears on the
  individual record.
- [Collision Detection](../guide-dev/collision-detection.md) -- implementation details for
  developers.
