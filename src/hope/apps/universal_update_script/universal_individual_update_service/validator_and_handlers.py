from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, cast

from django.core.exceptions import ValidationError
from django.core.validators import EmailValidator
from django.db import connection
from django.db.models import Model
from phonenumber_field.phonenumber import PhoneNumber

from hope.apps.core.currency_resolution import resolve_active_currency_or_none
from hope.apps.core.utils import timezone_datetime
from hope.apps.universal_update_script.universal_individual_update_service.validation_primitives import (
    is_valid_geolocation,
    parse_boolean,
    split_multiselect_values,
)
from hope.apps.utils.phone import is_valid_phone_number
from hope.models import (
    Area,
    BusinessArea,
    Country,
    Facility,
    FinancialInstitution,
    FlexibleAttribute,
    Household,
    Individual,
    Program,
)
from hope.models.currency import Currency
from hope.models.individual import ascii_name_validator, normalize_latin_name

_email_validator = EmailValidator()


@dataclass
class ValidationContext:
    business_area: BusinessArea
    program: Program
    areas_by_p_code: dict[str, Area] = field(default_factory=dict)
    countries_by_name: dict[str, Country] = field(default_factory=dict)
    facilities_by_key: dict[tuple[str, str], Facility] = field(default_factory=dict)
    financial_institutions_by_id: dict[int, FinancialInstitution] = field(default_factory=dict)
    flex_attributes: dict[tuple[int, str], FlexibleAttribute] = field(default_factory=dict)
    flex_choices_by_attr_id: dict[Any, set[str]] = field(default_factory=dict)


def handle_date_field(
    value: Any, name: str, household: Any, business_area: BusinessArea, program: Program, **kwargs: Any
) -> date | None:
    if value is None or value == "":
        return None
    return timezone_datetime(value).date()


def handle_datetime_field(
    value: Any, name: str, household: Any, business_area: BusinessArea, program: Program, **kwargs: Any
) -> datetime | None:
    if value is None or value == "":
        return None
    return timezone_datetime(value)


def handle_boolean_field(
    value: Any, name: str, household: Any, business_area: BusinessArea, program: Program, **kwargs: Any
) -> bool | None:
    if value is None or value == "":
        return None
    return parse_boolean(value)


def _parse_strict_integer(value: Any) -> int:
    if isinstance(value, bool):
        raise ValueError("Boolean is not a valid integer")
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not value.is_integer():
            raise ValueError("Float has fractional part")
        return int(value)
    if isinstance(value, str):
        return int(value.strip())
    raise TypeError("Unsupported integer type")


def _parse_strict_decimal(value: Any) -> float:
    if isinstance(value, bool):
        raise ValueError("Boolean is not a valid decimal")
    try:
        parsed = Decimal(str(value).strip())
    except InvalidOperation as exc:
        raise ValueError("Not a valid decimal") from exc
    if not parsed.is_finite():
        raise ValueError("Non-finite decimal")
    return float(parsed)


def handle_integer_field(
    value: Any, name: str, household: Any, business_area: BusinessArea, program: Program, **kwargs: Any
) -> int | None:
    if value is None or value == "":
        return None
    return _parse_strict_integer(value)


def handle_country_field(  # noqa: PLR0913 – uniform validator interface
    value: Any,
    name: str,
    household: Any,
    business_area: BusinessArea,
    program: Program,
    *,
    ctx: ValidationContext,
) -> Country | None:
    if value is None or value == "":
        return None
    return ctx.countries_by_name[value]


def validate_country(  # noqa: PLR0913 – uniform validator interface
    value: Any,
    name: str,
    model_class: Any,
    business_area: BusinessArea,
    program: Program,
    *,
    ctx: ValidationContext,
) -> str | None:
    if value is None or value == "":
        return None
    if value not in ctx.countries_by_name:
        return f"Country not found for column {name} and value {value}"
    return None


def handle_multiselect_field(
    value: Any, name: str, household: Any, business_area: BusinessArea, program: Program, **kwargs: Any
) -> list[str] | None:
    if value is None or value == "":
        return None
    return split_multiselect_values(value)


ADMIN_LEVEL_BY_FIELD: dict[str, int] = {
    "admin1": 1,
    "admin2": 2,
    "admin3": 3,
    "admin4": 4,
}


def _lookup_area(value: Any, *, ctx: ValidationContext) -> Area | None:
    return ctx.areas_by_p_code.get(str(value))


def handle_admin_field(  # noqa: PLR0913 – uniform validator interface
    value: Any,
    name: str,
    household: Any,
    business_area: BusinessArea,
    program: Program,
    *,
    ctx: ValidationContext,
) -> Area | None:
    if value is None or value == "":
        return None
    return ctx.areas_by_p_code[str(value)]


def validate_admin(  # noqa: PLR0913 – uniform validator interface
    value: Any,
    name: str,
    model_class: Any,
    business_area: BusinessArea,
    program: Program,
    *,
    ctx: ValidationContext,
) -> str | None:
    if value is None or value == "":
        return None
    area = _lookup_area(value, ctx=ctx)
    if area is None:
        return f"Administrative area {name} with p_code {value} not found"
    expected_level = ADMIN_LEVEL_BY_FIELD.get(name)
    if expected_level is not None and area.area_type.area_level != expected_level:
        return (
            f"Administrative area {name} with p_code {value} has level {area.area_type.area_level}, "
            f"expected level {expected_level}"
        )
    return None


def _resolve_effective_admin_areas(
    row_admin_values: dict[str, Any],
    household: Household,
    *,
    ctx: ValidationContext,
) -> tuple[dict[int, Area | None], set[int], set[int]]:
    effective_areas: dict[int, Area | None] = {}
    updated_levels: set[int] = set()
    invalid_levels: set[int] = set()

    for field_name, level in ADMIN_LEVEL_BY_FIELD.items():
        incoming = row_admin_values.get(field_name)
        if incoming is None or incoming == "":
            effective_areas[level] = getattr(household, field_name, None)
            continue
        updated_levels.add(level)
        area = _lookup_area(incoming, ctx=ctx)
        if area is None or area.area_type.area_level != level:
            invalid_levels.add(level)
            effective_areas[level] = None
        else:
            effective_areas[level] = area

    return effective_areas, updated_levels, invalid_levels


def validate_admin_hierarchy(
    row_admin_values: dict[str, Any],
    household: Household,
    business_area: BusinessArea,
    *,
    ctx: ValidationContext,
) -> dict[str, str]:
    """Validate parent-child consistency across admin1..admin4 using effective row + household values."""
    effective_areas, updated_levels, invalid_levels = _resolve_effective_admin_areas(
        row_admin_values, household, ctx=ctx
    )

    errors: dict[str, str] = {}
    for level in (2, 3, 4):
        parent_level = level - 1
        if (level not in updated_levels and parent_level not in updated_levels) or (
            level in invalid_levels or parent_level in invalid_levels
        ):
            continue
        child_area = effective_areas[level]
        parent_area = effective_areas[parent_level]
        if child_area is None:
            continue
        child_field = f"admin{level}"
        parent_field = f"admin{parent_level}"
        if parent_area is None:
            errors[child_field] = (
                f"Administrative area {child_field} ({child_area.p_code}) requires parent {parent_field} to be set"
            )
        elif child_area.parent_id != parent_area.id:
            if level in updated_levels:
                errors[child_field] = (
                    f"Administrative area {child_field} ({child_area.p_code}) does not belong to "
                    f"parent {parent_field} ({parent_area.p_code})"
                )
            else:
                errors[parent_field] = (
                    f"Administrative area {parent_field} ({parent_area.p_code}) does not match "
                    f"existing child {child_field} ({child_area.p_code})"
                )
    return errors


FACILITY_ADMIN_P_CODE_COLUMN = "facility_admin_p_code"


def handle_facility_field(  # noqa: PLR0913 – uniform validator interface
    value: Any,
    name: str,
    household: Any,
    business_area: BusinessArea,
    program: Program,
    *,
    ctx: ValidationContext,
    admin_p_code: Any = None,
) -> Facility | None:
    if value is None or value == "":
        return None
    return ctx.facilities_by_key[(str(value), str(admin_p_code))]


def validate_facility(  # noqa: PLR0913 – uniform validator interface
    value: Any,
    name: str,
    model_class: Any,
    business_area: BusinessArea,
    program: Program,
    *,
    ctx: ValidationContext,
    admin_p_code: Any = None,
) -> str | None:
    if value is None or value == "":
        return None
    if admin_p_code is None or admin_p_code == "":
        return f"Column {FACILITY_ADMIN_P_CODE_COLUMN} is required when {name} is set"
    if (str(value), str(admin_p_code)) not in ctx.facilities_by_key:
        return (
            f"Facility with name {value} and admin_area p_code {admin_p_code} "
            f"not found in business area {business_area.slug}"
        )
    return None


def handle_currency_field(
    value: Any, name: str, household: Household, business_area: BusinessArea, program: Program, **kwargs: Any
) -> Currency | None:
    if value is None or value == "":
        return None
    return resolve_active_currency_or_none(value)


def validate_currency(
    value: Any, name: str, model_class: Any, business_area: BusinessArea, program: Program, **kwargs: Any
) -> str | None:
    if value is None or value == "":
        return None
    if resolve_active_currency_or_none(value) is None:
        return f"Invalid currency code {value}"
    return None


def validate_date(
    value: Any, name: str, model_class: Any, business_area: BusinessArea, program: Program, **kwargs: Any
) -> str | None:
    if value is None or value == "":
        return None
    try:
        timezone_datetime(value).date()
    except (ValueError, TypeError, AttributeError):
        return f"{value} for column {name} is not a valid date"
    return None


def validate_birth_date(
    value: Any, name: str, model_class: Any, business_area: BusinessArea, program: Program, **kwargs: Any
) -> str | None:
    if value is None or value == "":
        return None
    try:
        parsed_date = timezone_datetime(value).date()
    except (ValueError, TypeError, AttributeError):
        return f"{value} for column {name} is not a valid date"
    if parsed_date >= date.today():
        return f"{value} for column {name}: Birth date must be in the past"
    return None


def _validate_bounded_integer(
    value: Any,
    name: str,
    model_class: type[Model],
    *,
    min_value: int | None = None,
) -> str | None:
    if value is None or value == "":
        return None
    try:
        parsed = _parse_strict_integer(value)
    except (ValueError, TypeError):
        return f"{value} for column {name} is not a valid integer"
    field = model_class._meta.get_field(name)
    db_min, db_max = connection.ops.integer_field_range(field.get_internal_type())
    effective_min = db_min if min_value is None else (max(min_value, db_min) if db_min is not None else min_value)
    if effective_min is not None and parsed < effective_min:
        return f"{value} for column {name} must be at least {effective_min}"
    if db_max is not None and parsed > db_max:
        return f"{value} for column {name} must be at most {db_max}"
    return None


def validate_integer(
    value: Any, name: str, model_class: type[Model], business_area: BusinessArea, program: Program, **kwargs: Any
) -> str | None:
    return _validate_bounded_integer(value, name, model_class)


def validate_positive_integer(
    value: Any, name: str, model_class: type[Model], business_area: BusinessArea, program: Program, **kwargs: Any
) -> str | None:
    return _validate_bounded_integer(value, name, model_class, min_value=1)


def validate_email(
    value: Any, name: str, model_class: Any, business_area: BusinessArea, program: Program, **kwargs: Any
) -> str | None:
    if value is None or value == "":
        return None
    try:
        _email_validator(str(value))
    except ValidationError:
        return f"{value} for column {name} is not a valid email address"
    return None


def validate_phone_number(
    value: Any, name: str, model_class: Any, business_area: BusinessArea, program: Program, **kwargs: Any
) -> str | None:
    if value is None or value == "":
        return None
    is_valid = is_valid_phone_number(value)
    if not is_valid:
        return f"{value} for column {name} is not a valid phone number"
    return None


def validate_max_length(
    value: Any, name: str, model_class: Any, business_area: BusinessArea, program: Program, **kwargs: Any
) -> str | None:
    if value is None or value == "":
        return None
    max_length = model_class._meta.get_field(name).max_length
    if max_length is not None and len(str(value)) > max_length:
        return f"{value} for column {name} must be at most {max_length} characters"
    return None


def _get_field_choices_values(model_class: type[Model], field_name: str) -> list[Any]:
    field = model_class._meta.get_field(field_name)
    if field.choices:
        return [key for key, _display in field.choices]
    return []


def validate_choices(
    value: Any, name: str, model_class: Any, business_area: BusinessArea, program: Program, **kwargs: Any
) -> str | None:
    if value is None or value == "":
        return None
    choices = _get_field_choices_values(model_class, name)
    if value not in choices:
        return f"Invalid value {value} for column {name} allowed values are {choices}"
    return None


def validate_multiselect_choices(
    value: Any, name: str, model_class: Any, business_area: BusinessArea, program: Program, **kwargs: Any
) -> str | None:
    if value is None or value == "":
        return None
    items = split_multiselect_values(value)
    choices = _get_field_choices_values(model_class, name)
    if not items or any(item not in choices for item in items):
        return f"Invalid value {value} for column {name} allowed values are {choices}"
    return None


def validate_latin_name(
    value: Any, name: str, model_class: Any, business_area: BusinessArea, program: Program, **kwargs: Any
) -> str | None:
    if value is None or value == "":
        return None
    try:
        ascii_name_validator(normalize_latin_name(value))
    except ValidationError as e:
        return f"Invalid value {value} for column {name}: {e.message}"
    return None


def handle_latin_name_field(
    value: Any, name: str, household: Any, business_area: BusinessArea, program: Program, **kwargs: Any
) -> Any:
    return normalize_latin_name(value)


def validate_boolean(
    value: Any, name: str, model_class: Any, business_area: BusinessArea, program: Program, **kwargs: Any
) -> str | None:
    if value is None or value == "":
        return None
    if parse_boolean(value) is None:
        return f"{value} for column {name} is not a valid boolean allowed values are TRUE or FALSE"
    return None


def _associated_with_for_model(model_or_instance: Any) -> int:
    if model_or_instance is Individual or isinstance(model_or_instance, Individual):
        return FlexibleAttribute.ASSOCIATED_WITH_INDIVIDUAL
    return FlexibleAttribute.ASSOCIATED_WITH_HOUSEHOLD


def _lookup_flex_attribute(
    name: str,
    associated_with: int,
    *,
    ctx: ValidationContext,
) -> tuple[FlexibleAttribute | None, set[str]]:
    attr = ctx.flex_attributes.get((associated_with, name))
    choices = ctx.flex_choices_by_attr_id.get(attr.id, set()) if attr is not None else set()
    return attr, choices


def _validate_decimal_value(value: Any, name: str) -> str | None:
    try:
        _parse_strict_decimal(value)
    except (ValueError, TypeError):
        return f"{value} for column {name} is not a valid decimal"
    return None


def _validate_date_value(value: Any, name: str) -> str | None:
    try:
        timezone_datetime(value).date()
    except (ValueError, TypeError, AttributeError):
        return f"{value} for column {name} is not a valid date"
    return None


def _validate_integer_value(value: Any, name: str) -> str | None:
    try:
        _parse_strict_integer(value)
    except (ValueError, TypeError):
        return f"{value} for column {name} is not a valid integer"
    return None


def _validate_geopoint_flex_value(value: Any, name: str) -> str | None:
    if not is_valid_geolocation(value):
        return f"{value} for column {name} is not a valid geopoint"
    return None


def _validate_select_one_flex_value(value: Any, name: str, valid_choices: set[str]) -> str | None:
    if str(value) not in valid_choices:
        return f"Invalid value {value} for column {name} allowed values are {sorted(valid_choices)}"
    return None


def _validate_select_many_flex_value(value: Any, name: str, valid_choices: set[str]) -> str | None:
    tokens = split_multiselect_values(value)
    if not tokens or any(token not in valid_choices for token in tokens):
        return f"Invalid value {value} for column {name} allowed values are {sorted(valid_choices)}"
    return None


_FLEX_TYPE_VALIDATORS: dict[str, Callable[[Any, str, FlexibleAttribute, set[str]], str | None]] = {
    FlexibleAttribute.IMAGE: lambda _v, name, _a, _c: f"Image flex field {name} cannot be updated via Universal Update",
    FlexibleAttribute.INTEGER: lambda v, name, _a, _c: _validate_integer_value(v, name),
    FlexibleAttribute.DECIMAL: lambda v, name, _a, _c: _validate_decimal_value(v, name),
    FlexibleAttribute.DATE: lambda v, name, _a, _c: _validate_date_value(v, name),
    FlexibleAttribute.GEOPOINT: lambda v, name, _a, _c: _validate_geopoint_flex_value(v, name),
    FlexibleAttribute.SELECT_ONE: lambda v, name, _a, choices: _validate_select_one_flex_value(v, name, choices),
    FlexibleAttribute.SELECT_MANY: lambda v, name, _a, choices: _validate_select_many_flex_value(v, name, choices),
    FlexibleAttribute.PDU: lambda _v, name, _a, _c: f"PDU flex field {name} cannot be updated via Universal Update",
}


def validate_flex_field(  # noqa: PLR0913 – uniform validator interface
    value: Any,
    name: str,
    model_class: Any,
    business_area: BusinessArea,
    program: Program,
    *,
    ctx: ValidationContext,
) -> str | None:
    if value is None or value == "":
        return None
    associated_with = _associated_with_for_model(model_class)
    flex_attr, valid_choices = _lookup_flex_attribute(name, associated_with, ctx=ctx)
    if flex_attr is None:
        return f"Flex field {name} not found"
    validator_fn = _FLEX_TYPE_VALIDATORS.get(flex_attr.type)
    if validator_fn is None:
        return None
    return validator_fn(value, name, flex_attr, valid_choices)


_FLEX_TYPE_HANDLERS: dict[str, Callable[[Any, FlexibleAttribute], Any]] = {
    FlexibleAttribute.INTEGER: lambda v, _a: _parse_strict_integer(v),
    FlexibleAttribute.DECIMAL: lambda v, _a: _parse_strict_decimal(v),
    FlexibleAttribute.DATE: lambda v, _a: timezone_datetime(v).date().isoformat(),
    FlexibleAttribute.GEOPOINT: lambda v, _a: [float(part.strip()) for part in str(v).split(",")],
    FlexibleAttribute.SELECT_MANY: lambda v, _a: split_multiselect_values(v),
}


def handle_flex_field(  # noqa: PLR0913 – uniform validator interface
    value: Any,
    column_name: str,
    target_object: Any,
    business_area: BusinessArea,
    program: Program,
    *,
    ctx: ValidationContext,
) -> Any:
    if value is None or value == "":
        return None
    attr_name = column_name.split("__", 1)[1] if "__" in column_name else column_name
    associated_with = _associated_with_for_model(target_object)
    flex_attr, _choices = _lookup_flex_attribute(attr_name, associated_with, ctx=ctx)
    if flex_attr is None:
        return value
    handler_fn = _FLEX_TYPE_HANDLERS.get(flex_attr.type)
    if handler_fn is None:
        return str(value)
    return handler_fn(value, flex_attr)


def boolean_generator_handler(value: Any) -> Any:
    return "TRUE" if value else "FALSE"


def list_generator_handler(value: list[Any]) -> str:
    return ",".join(str(item) for item in value)


def simple_generator_handler(value: Any) -> Any:
    return value


GENERATOR_TYPE_HANDLER = {
    bool: boolean_generator_handler,
    datetime: lambda value: value.replace(tzinfo=None).isoformat(),
    Area: lambda value: value.p_code,
    Country: lambda value: value.name,
    Facility: lambda value: value.name,
    PhoneNumber: str,
    Currency: lambda value: value.code,
}


def get_generator_handler(value: Any) -> Callable:
    handler = GENERATOR_TYPE_HANDLER.get(type(value))
    if handler is not None:
        return cast("Callable", handler)
    if isinstance(value, list):
        return list_generator_handler
    return simple_generator_handler
