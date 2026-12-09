from datetime import date, datetime
from typing import Any, Callable, cast

from django.core.exceptions import ValidationError
from django.core.validators import EmailValidator
from django.db import connection
from django.db.models import Model
from phonenumber_field.phonenumber import PhoneNumber

from hope.apps.core.currency_resolution import resolve_active_currency_or_none
from hope.apps.core.utils import timezone_datetime
from hope.apps.utils.phone import is_valid_phone_number
from hope.models import Area, BusinessArea, Country, Facility, Household, Program
from hope.models.currency import Currency
from hope.models.individual import ascii_name_validator, normalize_latin_name

_email_validator = EmailValidator()


def handle_date_field(
    value: Any, name: str, household: Any, business_area: BusinessArea, program: Program
) -> date | None:
    if value is None or value == "":
        return None
    return timezone_datetime(value).date()


def handle_datetime_field(
    value: Any, name: str, household: Any, business_area: BusinessArea, program: Program
) -> datetime | None:
    if value is None or value == "":
        return None
    return timezone_datetime(value)


def handle_simple_field(value: Any, name: str, household: Any, business_area: BusinessArea, program: Program) -> Any:
    return value


def handle_boolean_field(value: Any, name: str, household: Any, business_area: BusinessArea, program: Program) -> Any:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return value
    return value == "TRUE"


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


def handle_integer_field(
    value: Any, name: str, household: Any, business_area: BusinessArea, program: Program
) -> int | None:
    if value is None or value == "":
        return None
    return _parse_strict_integer(value)


def handle_country_field(
    value: Any, name: str, household: Any, business_area: BusinessArea, program: Program
) -> Country | None:
    if value is None or value == "":
        return None
    return Country.objects.get(name=value)


def validate_country(
    value: Any,
    name: str,
    model_class: Any,
    business_area: BusinessArea,
    program: Program,
) -> str | None:
    if value is None or value == "":
        return None
    if not Country.objects.filter(name=value).exists():
        return f"Country not found for column {name} and value {value}"
    return None


def handle_multiselect_field(
    value: Any, name: str, household: Any, business_area: BusinessArea, program: Program
) -> list[str] | None:
    if value is None or value == "":
        return None
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return [item.strip() for item in str(value).split(",") if item.strip()]


ADMIN_LEVEL_BY_FIELD: dict[str, int] = {
    "admin1": 1,
    "admin2": 2,
    "admin3": 3,
    "admin4": 4,
}


def handle_admin_field(
    value: Any, name: str, household: Any, business_area: BusinessArea, program: Program
) -> Area | None:
    if value is None or value == "":
        return None
    countries = business_area.countries.all()
    return Area.objects.get(p_code=value, area_type__country__in=countries)


def validate_admin(
    value: Any,
    name: str,
    model_class: Any,
    business_area: BusinessArea,
    program: Program,
) -> str | None:
    if value is None or value == "":
        return None
    countries = business_area.countries.all()
    area = Area.objects.select_related("area_type").filter(p_code=value, area_type__country__in=countries).first()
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
    business_area: BusinessArea,
) -> tuple[dict[int, Area | None], set[int], set[int]]:
    countries = business_area.countries.all()
    effective_areas: dict[int, Area | None] = {}
    updated_levels: set[int] = set()
    invalid_levels: set[int] = set()

    for field_name, level in ADMIN_LEVEL_BY_FIELD.items():
        incoming = row_admin_values.get(field_name)
        if incoming is None or incoming == "":
            effective_areas[level] = getattr(household, field_name, None)
            continue
        updated_levels.add(level)
        area = (
            Area.objects.select_related("area_type").filter(p_code=incoming, area_type__country__in=countries).first()
        )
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
) -> dict[str, str]:
    """Validate parent-child consistency across admin1..admin4 using effective row + household values."""
    effective_areas, updated_levels, invalid_levels = _resolve_effective_admin_areas(
        row_admin_values, household, business_area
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


def handle_facility_field(  # noqa: PLR0913, PLR0917
    value: Any,
    name: str,
    household: Any,
    business_area: BusinessArea,
    program: Program,
    admin_p_code: Any = None,
) -> Facility | None:
    if value is None or value == "":
        return None
    return Facility.objects.get(
        name=value,
        business_area=business_area,
        admin_area__p_code=admin_p_code,
    )


def validate_facility(  # noqa: PLR0913, PLR0917
    value: Any,
    name: str,
    model_class: Any,
    business_area: BusinessArea,
    program: Program,
    admin_p_code: Any = None,
) -> str | None:
    if value is None or value == "":
        return None
    if admin_p_code is None or admin_p_code == "":
        return f"Column {FACILITY_ADMIN_P_CODE_COLUMN} is required when {name} is set"
    if not Facility.objects.filter(
        name=value,
        business_area=business_area,
        admin_area__p_code=admin_p_code,
    ).exists():
        return (
            f"Facility with name {value} and admin_area p_code {admin_p_code} "
            f"not found in business area {business_area.slug}"
        )
    return None


def handle_currency_field(
    value: Any, name: str, household: Household, business_area: BusinessArea, program: Program
) -> Currency | None:
    if value is None or value == "":
        return None
    return resolve_active_currency_or_none(value)


def validate_currency(
    value: Any, name: str, model_class: Any, business_area: BusinessArea, program: Program
) -> str | None:
    if value is None or value == "":
        return None
    if resolve_active_currency_or_none(value) is None:
        return f"Invalid currency code {value}"
    return None


def validate_string(
    value: Any,
    name: str,
    model_class: Any,
    business_area: BusinessArea,
    program: Program,
) -> str | None:
    return None


def validate_date(
    value: Any,
    name: str,
    model_class: Any,
    business_area: BusinessArea,
    program: Program,
) -> str | None:
    if value is None or value == "":
        return None
    try:
        timezone_datetime(value).date()
    except (ValueError, TypeError, AttributeError):
        return f"{value} for column {name} is not a valid date"
    return None


def validate_birth_date(
    value: Any,
    name: str,
    model_class: Any,
    business_area: BusinessArea,
    program: Program,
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
    min_value: int,
) -> str | None:
    if value is None or value == "":
        return None
    try:
        parsed = _parse_strict_integer(value)
    except (ValueError, TypeError):
        return f"{value} for column {name} is not a valid integer"
    field = model_class._meta.get_field(name)
    db_min, db_max = connection.ops.integer_field_range(field.get_internal_type())
    effective_min = max(min_value, db_min) if db_min is not None else min_value
    if parsed < effective_min:
        return f"{value} for column {name} must be at least {effective_min}"
    if db_max is not None and parsed > db_max:
        return f"{value} for column {name} must be at most {db_max}"
    return None


def validate_integer(
    value: Any,
    name: str,
    modified_object: Any,
    business_area: BusinessArea,
    program: Program,
) -> str | None:
    if value is None or value == "":
        return None
    try:
        _parse_strict_integer(value)
    except (ValueError, TypeError):
        return f"{value} for column {name} is not a valid integer"
    return None


def validate_positive_integer(
    value: Any,
    name: str,
    model_class: type[Model],
    business_area: BusinessArea,
    program: Program,
) -> str | None:
    return _validate_bounded_integer(value, name, model_class, min_value=1)


def validate_non_negative_integer(
    value: Any,
    name: str,
    model_class: type[Model],
    business_area: BusinessArea,
    program: Program,
) -> str | None:
    return _validate_bounded_integer(value, name, model_class, min_value=0)


def validate_email(
    value: Any,
    name: str,
    model_class: Any,
    business_area: BusinessArea,
    program: Program,
) -> str | None:
    if value is None or value == "":
        return None
    try:
        _email_validator(str(value))
    except ValidationError:
        return f"{value} for column {name} is not a valid email address"
    return None


def validate_phone_number(
    value: Any,
    name: str,
    model_class: Any,
    business_area: BusinessArea,
    program: Program,
) -> str | None:
    if value is None or value == "":
        return None
    is_valid = is_valid_phone_number(value)
    if not is_valid:
        return f"{value} for column {name} is not a valid phone number"
    return None


def _get_field_choices_values(model_class: type[Model], field_name: str) -> list[Any]:
    field = model_class._meta.get_field(field_name)
    if field.choices:
        return [key for key, _display in field.choices]
    return []


def validate_choices(
    value: Any,
    name: str,
    model_class: Any,
    business_area: BusinessArea,
    program: Program,
) -> str | None:
    if value is None or value == "":
        return None
    choices = _get_field_choices_values(model_class, name)
    if value not in choices:
        return f"Invalid value {value} for column {name} allowed values are {choices}"
    return None


def validate_multiselect_choices(
    value: Any,
    name: str,
    model_class: Any,
    business_area: BusinessArea,
    program: Program,
) -> str | None:
    if value is None or value == "":
        return None
    items = (
        [str(item).strip() for item in value if str(item).strip()]
        if isinstance(value, list)
        else [item.strip() for item in str(value).split(",") if item.strip()]
    )
    choices = _get_field_choices_values(model_class, name)
    if not items or any(item not in choices for item in items):
        return f"Invalid value {value} for column {name} allowed values are {choices}"
    return None


def validate_latin_name(
    value: Any,
    name: str,
    model_class: Any,
    business_area: BusinessArea,
    program: Program,
) -> str | None:
    if value is None or value == "":
        return None
    try:
        ascii_name_validator(normalize_latin_name(value))
    except ValidationError as e:
        return f"Invalid value {value} for column {name}: {e.message}"
    return None


def handle_latin_name_field(
    value: Any, name: str, household: Any, business_area: BusinessArea, program: Program
) -> Any:
    return normalize_latin_name(value)


def validate_boolean(
    value: Any,
    name: str,
    model_class: Any,
    business_area: BusinessArea,
    program: Program,
) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    if value not in ["TRUE", "FALSE"]:
        return f"{value} for column {name} is not a valid boolean allowed values are TRUE or FALSE"
    return None


def validate_flex_field_string(
    value: Any,
    name: str,
    model_class: Any,
    business_area: BusinessArea,
    program: Program,
) -> str | None:
    return None


def boolean_generator_handler(value: Any) -> Any:
    return "TRUE" if value else "FALSE"


def list_generator_handler(value: list[Any]) -> str:
    return ",".join(str(item) for item in value)


def simple_generator_handler(value: Any) -> Any:
    return value


GENERATOR_TYPE_HANDLER = {
    bool: boolean_generator_handler,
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
