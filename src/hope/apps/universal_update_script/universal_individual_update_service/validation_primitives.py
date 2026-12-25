from collections.abc import Iterable
import re
from typing import Any

from hope.apps.registration_data.validators import UploadXLSXInstanceValidator

_RDI_VALIDATOR = UploadXLSXInstanceValidator.__new__(UploadXLSXInstanceValidator)
_RDI_VALIDATOR.all_fields = {}

_MULTISELECT_SPLIT_REGEX = re.compile(r"[,\s;]+")
_TRUE_VALUES = frozenset({"true", "1"})
_FALSE_VALUES = frozenset({"false", "0"})


def normalize_excel_value(value: Any) -> Any:
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def is_valid_geolocation(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    return _RDI_VALIDATOR.geolocation_validator(value.strip(), "")


def choice_is_valid(value: Any, choices: Iterable[Any]) -> bool:
    return _RDI_VALIDATOR._validate_select_one_choice(value, {str(choice) for choice in choices})


def multiselect_choices_are_valid(value: Any, choices: Iterable[Any]) -> bool:
    items = split_multiselect_values(value)
    if not items:
        return False
    return _RDI_VALIDATOR._validate_select_many_choice(",".join(items), {str(choice) for choice in choices})


def canonical_single_choice(value: Any, choices: Iterable[Any]) -> Any:
    if value is None or value == "":
        return None
    stripped = str(value).strip()
    for choice in choices:
        if str(choice) == stripped:
            return choice
    return value


def canonical_multiselect_choices(value: Any, choices: Iterable[Any]) -> list[Any] | None:
    if value is None or value == "":
        return None
    choice_map = {str(choice): choice for choice in choices}
    result = []
    for token in split_multiselect_values(value):
        if token in choice_map:
            result.append(choice_map[token])
        elif token.upper() in choice_map:
            result.append(choice_map[token.upper()])
        else:
            result.append(token)
    return result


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
