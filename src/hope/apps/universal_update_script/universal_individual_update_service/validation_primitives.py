from collections.abc import Iterable
import re
from typing import Any

GEOLOCATION_REGEX = re.compile(r"^(-?\d+\.\d+?,\s*-?\d+\.\d+?)$")
_MULTISELECT_SPLIT_REGEX = re.compile(r"[,\s;]+")
_TRUE_VALUES = frozenset({"true", "1"})
_FALSE_VALUES = frozenset({"false", "0"})


def is_valid_geolocation(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    return bool(GEOLOCATION_REGEX.match(value.strip()))


def split_multiselect_values(value: Any) -> list[str]:
    if isinstance(value, list | tuple):
        return [str(part).strip() for part in value if str(part).strip()]
    return [part.strip() for part in _MULTISELECT_SPLIT_REGEX.split(str(value).strip()) if part.strip()]


def parse_boolean(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in _TRUE_VALUES:
            return True
        if normalized in _FALSE_VALUES:
            return False
    return None


def validate_document_number_regexes(document_number: str, regexes: Iterable[str]) -> bool:
    return all(bool(re.match(regex, document_number)) for regex in regexes)
