import logging
from typing import Any, Iterable

from hope.apps.registration_data.templatetags.smart_register import is_image
from hope.contrib.aurora.models import Record

logger = logging.getLogger(__name__)


def extract(records_ids: Iterable[int], raise_exception: bool = False) -> Any:
    def _filter(d: Any) -> Any:
        if isinstance(d, list):
            return [_filter(v) for v in d]
        if isinstance(d, dict):
            return {k: _filter(v) for k, v in d.items()}
        if is_image(d):
            return "::image::"
        return d

    records = Record.objects.filter(pk__in=records_ids)
    updated_records = []
    for record in records:
        try:
            data = _filter(record.get_data())
            if not isinstance(data, dict):
                data = {}

            individuals = data.get("individuals", {})
            if isinstance(individuals, dict):
                individuals_iter = list(individuals.values())
            elif isinstance(individuals, list):
                individuals_iter = individuals
            else:
                individuals_iter = []

            collectors = [individual for individual in individuals_iter if individual.get("role_i_c", "n") == "y"]
            heads = [individual for individual in individuals_iter if individual.get("relationship_i_c") == "head"]

            data["w_counters"] = {
                "individuals_num": len(individuals_iter),
                "collectors_num": len(collectors),
                "head": len(heads),
                "valid_phones": len([individual for individual in individuals_iter if individual.get("phone_no_i_c")]),
                "valid_taxid": len([head for head in heads if head.get("tax_id_no_i_c") and head.get("bank_account")]),
                "valid_payment": len(
                    [
                        individual
                        for individual in individuals_iter
                        if individual.get("tax_id_no_i_c") and individual.get("bank_account")
                    ]
                ),
                "birth_certificate": len(
                    [
                        individual
                        for individual in individuals_iter
                        if individual.get("birth_certificate_picture") == "::image::"
                    ]
                ),
                "disability_certificate_match": (
                    len(
                        [
                            individual
                            for individual in individuals_iter
                            if individual.get("disability_certificate_picture") == "::image::"
                        ]
                    )
                    == len([individual for individual in individuals_iter if individual.get("disability_i_c") == "y"])
                ),
                "collector_bank_account": len([individual.get("bank_account") for individual in collectors]) > 0,
            }
            record.data = data
            updated_records.append(record)
        except Exception as e:
            if raise_exception:
                raise
            logger.warning(e)

    # bulk_update all records
    Record.objects.bulk_update(updated_records, ["data"])
