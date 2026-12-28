"""Runs inside the pod. bulk_prod.sh calls run(apply=False) for validate and run(apply=True) for apply.

OPTIONS describe the layout of the current XLSX, so review them for every new file. Run `copy` again after a change.
"""

import fcntl
import os
import sys

from hope.one_time_scripts.bulk_add_individuals import bulk_add_individuals

XLSX_PATH = "/tmp/individuals.xlsx"  # noqa: S108 - private pod, fixed path shared with bulk_prod.sh
CREATED_IDS_PATH = "/tmp/created_ids.txt"  # noqa: S108 - private pod, fixed path shared with bulk_prod.sh
LOCK_PATH = "/tmp/bulk_add_individuals.lock"  # noqa: S108 - private pod

OPTIONS = {
    # row 1 is the header, row 2 describes the columns
    "header_row": 1,
    "first_data_row": 3,
    "column_aliases": {
        "unicef_id_HH_id": "unicef_id",
        "head of household_ individual_id": "individual_unicef_id",
    },
    # the individual in the column above must be the head of the household on the row
    "member_relationships": ("HEAD",),
}


def run(*, apply: bool) -> None:
    with open(LOCK_PATH, "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            sys.exit("ERROR: another validate/apply is still running in this pod. Wait for it to finish.")
        result = bulk_add_individuals(
            XLSX_PATH,
            os.environ["BA"],
            os.environ["EMAIL"],
            apply=apply,
            created_ids_path=CREATED_IDS_PATH,
            **OPTIONS,
        )
    if result["failed"]:
        sys.exit(f"ERROR: {len(result['failed'])} row(s) failed, see the FAIL lines above.")
