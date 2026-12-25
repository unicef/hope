from collections import Counter, defaultdict
from io import BytesIO
from itertools import batched
import logging
from typing import Any
from zipfile import BadZipFile

from django.db import transaction
from django.db.models import Prefetch
from django.utils.functional import cached_property
import openpyxl
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from openpyxl.worksheet.worksheet import Worksheet

from hope.apps.household.celery_tasks import recalculate_population_fields_async_task
from hope.apps.household.documents import get_household_doc, get_individual_doc
from hope.apps.household.services.household_recalculate_data import (
    KAB_SOURCE_FIELDS,
    RECALCULATION_INDIVIDUAL_FIELDS,
)
from hope.apps.program.signals import adjust_program_size
from hope.apps.registration_data.tasks.deduplicate import (
    DeduplicateTask,
    HardDocumentDeduplication,
)
from hope.apps.universal_update_script.universal_individual_update_service.all_updatable_fields import (
    get_account_fields,
    get_document_fields,
    get_household_flex_fields,
    get_individual_flex_fields,
    household_fields,
    individual_fields,
)
from hope.apps.universal_update_script.universal_individual_update_service.validation_primitives import (
    normalize_excel_value,
    parse_boolean,
    validate_document_number_regexes,
)
from hope.apps.universal_update_script.universal_individual_update_service.validator_and_handlers import (
    ADMIN_LEVEL_BY_FIELD,
    FACILITY_ADMIN_P_CODE_COLUMN,
    ValidationContext,
    _parse_strict_integer,
    get_generator_handler,
    get_household_admin_areas,
    resolve_admin_areas,
    validate_boolean,
)
from hope.apps.utils.elasticsearch_utils import populate_index
from hope.apps.utils.phone import calculate_phone_numbers_validity
from hope.models import (
    Account,
    AccountType,
    Area,
    Country,
    Document,
    DocumentType,
    Facility,
    FinancialInstitution,
    FlexibleAttribute,
    Household,
    Individual,
    UniversalUpdate,
)

logger = logging.getLogger(__name__)


class UniversalIndividualUpdateService:
    def __init__(
        self,
        universal_update: UniversalUpdate,
        ignore_empty_values: bool = True,
        deduplicate_es: bool = True,
        deduplicate_documents: bool = True,
        batch_size: int = 1000,
    ) -> None:
        self.universal_update = universal_update
        self.business_area = universal_update.program.business_area
        self.program = universal_update.program
        self.file_path = universal_update.update_file
        document_types = DocumentType.objects.prefetch_related("validators")
        self.document_types = {f"{document_type.key}_no_i_c": document_type for document_type in document_types}
        self.household_fields = {
            column_name: data
            for column_name, data in household_fields.items()
            if data[0] in universal_update.household_fields or column_name in universal_update.household_fields
        }
        self.individual_fields = {
            column_name: data
            for column_name, data in individual_fields.items()
            if data[0] in universal_update.individual_fields
        }
        self.individual_flex_fields = {
            column_name: data
            for column_name, data in get_individual_flex_fields().items()
            if data[0] in universal_update.individual_flex_fields_fields
        }
        self.household_flex_fields = {
            column_name: data
            for column_name, data in get_household_flex_fields().items()
            if data[0] in universal_update.household_flex_fields_fields
        }
        self.document_fields = []
        for document_no_column_name, _ in get_document_fields():
            key = self.document_types[document_no_column_name].key
            if key in universal_update.document_types.values_list("key", flat=True):
                self.document_fields.append((document_no_column_name, f"{key}_country_i_c"))
        self.account_data_fields = {
            account_type: data
            for account_type, data in get_account_fields().items()
            if account_type in universal_update.account_types.values_list("key", flat=True)
        }
        self.ignore_empty_values = ignore_empty_values
        self.deduplicate_es = deduplicate_es
        self.deduplicate_documents = deduplicate_documents
        self.countries = {country.name: country for country in Country.objects.all()}
        self.delivery_mechanisms_account_types = {at.key: at for at in AccountType.objects.all()}
        self.batch_size = batch_size

    @cached_property
    def ctx(self) -> ValidationContext:
        return self._build_validation_context()

    def _build_validation_context(self) -> ValidationContext:
        areas_by_p_code = {
            area.p_code: area
            for area in Area.objects.select_related("area_type", "parent__parent__parent").filter(
                area_type__country__in=self.business_area.countries.all(),
                p_code__isnull=False,
            )
            if area.p_code
        }
        facilities_by_key = {
            (facility.name, facility.admin_area.p_code): facility
            for facility in Facility.objects.select_related("admin_area").filter(
                business_area=self.business_area,
                admin_area__isnull=False,
            )
            if facility.admin_area.p_code
        }
        financial_institutions_by_id = FinancialInstitution.objects.in_bulk()
        flex_attributes: dict[tuple[int, str], FlexibleAttribute] = {}
        flex_choices_by_attr_id: dict[Any, set[str]] = {}
        selected_ind_flex = set(self.universal_update.individual_flex_fields_fields)
        selected_hh_flex = set(self.universal_update.household_flex_fields_fields)
        if selected_ind_flex or selected_hh_flex:
            for attr in (
                FlexibleAttribute.objects.filter(name__in=selected_ind_flex | selected_hh_flex)
                .select_related("pdu_data")
                .prefetch_related("choices")
            ):
                flex_attributes[(attr.associated_with, attr.name)] = attr
                flex_choices_by_attr_id[attr.id] = {choice.name for choice in attr.choices.all()}
        return ValidationContext(
            business_area=self.business_area,
            program=self.program,
            areas_by_p_code=areas_by_p_code,
            countries_by_name=self.countries,
            facilities_by_key=facilities_by_key,
            financial_institutions_by_id=financial_institutions_by_id,
            flex_attributes=flex_attributes,
            flex_choices_by_attr_id=flex_choices_by_attr_id,
        )

    def print_message(self, text: str) -> None:
        self.universal_update.save_logs(text)
        logger.info(text)

    def get_template_columns(self) -> list[str]:
        columns = ["unicef_id"]
        columns += list(self.individual_fields)
        columns += list(self.individual_flex_fields)
        for field_name in self.household_fields:
            columns.append(field_name)
            if field_name == "facility":
                columns.append(FACILITY_ADMIN_P_CODE_COLUMN)
        columns += list(self.household_flex_fields)
        for col_pair in self.document_fields:
            columns.extend(col_pair)
        for lists in self.account_data_fields.values():
            for pair in lists:
                columns.append(pair[0])
        return columns

    def validate_headers(self, headers: list[Any]) -> list[str]:
        header_set = set(headers)
        errors: list[str] = []
        if "unicef_id" not in header_set:
            errors.append("Missing required column header: unicef_id")
        required_columns = [
            *self.individual_fields,
            *self.individual_flex_fields,
            *self.household_fields,
            *self.household_flex_fields,
        ]
        if "facility" in self.household_fields:
            required_columns.append(FACILITY_ADMIN_P_CODE_COLUMN)
        for number_col, country_col in self.document_fields:
            required_columns.extend((number_col, country_col))
        for account_type, account_columns_mapping in self.account_data_fields.items():
            wildcard = f"account__{account_type}__*"
            required_columns.extend(col for col, _ in account_columns_mapping if col != wildcard)
        errors.extend(f"Missing required column header: {col}" for col in required_columns if col not in header_set)
        return errors

    def _validate_household_fields_dict(
        self, row: tuple[Any, ...], headers: list[str], household: Any
    ) -> dict[str, str]:
        field_errors: dict[str, str] = {}
        for field, (name, validator, _handler) in self.household_fields.items():
            value = row[headers.index(field)]
            if validator is None:
                continue
            kwargs: dict[str, Any] = {}
            if name == "facility" and FACILITY_ADMIN_P_CODE_COLUMN in headers:
                kwargs["admin_p_code"] = row[headers.index(FACILITY_ADMIN_P_CODE_COLUMN)]
            error = validator(value, name, Household, self.business_area, self.program, ctx=self.ctx, **kwargs)
            if error:
                field_errors[field] = error
        return field_errors

    def _validate_individual_fields_dict(self, row: tuple[Any, ...], headers: list[str]) -> dict[str, str]:
        field_errors: dict[str, str] = {}
        for field, (name, validator, _handler) in self.individual_fields.items():
            if validator is None:
                continue
            value = row[headers.index(field)]
            error = validator(value, name, Individual, self.business_area, self.program, ctx=self.ctx)
            if error:
                field_errors[field] = error
        return field_errors

    def _validate_individual_flex_fields_dict(self, row: tuple[Any, ...], headers: list[str]) -> dict[str, str]:
        field_errors: dict[str, str] = {}
        for field, (name, validator, _handler) in self.individual_flex_fields.items():
            value = row[headers.index(field)]
            error = validator(value, name, Individual, self.business_area, self.program, ctx=self.ctx)
            if error:
                field_errors[field] = error
        return field_errors

    def _validate_household_flex_fields_dict(self, row: tuple[Any, ...], headers: list[str]) -> dict[str, str]:
        field_errors: dict[str, str] = {}
        for field, (name, validator, _handler) in self.household_flex_fields.items():
            value = row[headers.index(field)]
            error = validator(value, name, Household, self.business_area, self.program, ctx=self.ctx)
            if error:
                field_errors[field] = error
        return field_errors

    def _validate_documents_dict(
        self,
        row: tuple[Any, ...],
        headers: list[str],
        individual: Individual,
    ) -> dict[str, str]:
        field_errors: dict[str, str] = {}
        individual_docs = list(individual.documents.all())
        for number_column_name, country_column_name in self.document_fields:
            document_type = self.document_types[number_column_name]
            number_text = row[headers.index(number_column_name)]
            country_text = row[headers.index(country_column_name)]
            number_empty = number_text is None or number_text == ""
            country_empty = country_text is None or country_text == ""
            if number_empty and country_empty:
                continue
            if number_empty:
                field_errors[number_column_name] = (
                    f"Document number is required for field {number_column_name} when {country_column_name} is set"
                )
            elif sum(1 for d in individual_docs if d.type_id == document_type.id) > 1:
                field_errors[number_column_name] = f"Multiple documents with document type {document_type} found"
            else:
                regexes = [validator.regex for validator in document_type.validators.all()]
                if not validate_document_number_regexes(str(number_text), regexes):
                    field_errors[number_column_name] = (
                        f"Document number {number_text} for field {number_column_name} does not match required format"
                    )
            if country_empty or country_text not in self.countries:
                field_errors[country_column_name] = (
                    f"Country not found for field {country_column_name} and value {country_text}"
                )
        return field_errors

    def _validate_account_type_dict(
        self,
        row: tuple[Any, ...],
        headers: list[str],
        account_type: str,
        account_columns_mapping: Any,
    ) -> dict[str, str]:
        field_errors: dict[str, str] = {}
        columns_from_header = self.get_all_account_columns(
            account_type, headers, [x for x, _y in account_columns_mapping]
        )
        all_account_fields = [*account_columns_mapping, *columns_from_header]
        updating_anything = False
        had_financial_institution = False
        fi_column_name = f"account__{account_type}__financial_institution_pk"
        for column_name, field_name in all_account_fields:
            if column_name == f"account__{account_type}__*" or column_name not in headers:
                continue
            value = row[headers.index(column_name)]
            if value is None or value == "":
                continue
            updating_anything = True
            if field_name == "financial_institution":
                fi_column_name = column_name
                had_financial_institution = True
                try:
                    fi_id = _parse_strict_integer(value)
                except (ValueError, TypeError):
                    field_errors[column_name] = f"Financial institution ID must be a number for field {column_name}"
                else:
                    if fi_id not in self.ctx.financial_institutions_by_id:
                        field_errors[column_name] = (
                            f"Financial institution with ID {fi_id} not found for field {column_name}"
                        )
        if updating_anything and not had_financial_institution:
            field_errors[fi_column_name] = (
                f"Financial institution ID must be provided for account type {account_type}"
                f" if any other field is updated"
            )
        return field_errors

    def _validate_accounts_dict(
        self,
        row: tuple[Any, ...],
        headers: list[str],
    ) -> dict[str, str]:
        field_errors: dict[str, str] = {}
        for account_type, account_columns_mapping in self.account_data_fields.items():
            field_errors.update(self._validate_account_type_dict(row, headers, account_type, account_columns_mapping))
        return field_errors

    def _validate_row_dict(
        self,
        row: tuple[Any, ...],
        headers: list[str],
        individual: Individual,
        household: Household,
    ) -> tuple[dict[str, str], list[str]]:
        field_errors: dict[str, str] = {}
        field_errors.update(self._validate_household_fields_dict(row, headers, household))
        field_errors.update(self._validate_individual_fields_dict(row, headers))
        field_errors.update(self._validate_individual_flex_fields_dict(row, headers))
        field_errors.update(self._validate_household_flex_fields_dict(row, headers))
        field_errors.update(self._validate_documents_dict(row, headers, individual))
        field_errors.update(self._validate_accounts_dict(row, headers))
        return field_errors, []

    def _get_household_conflict_columns(self, headers: list[str]) -> list[str]:
        cols = [*self.household_fields, *self.household_flex_fields]
        if "facility" in self.household_fields and FACILITY_ADMIN_P_CODE_COLUMN in headers:
            cols.append(FACILITY_ADMIN_P_CODE_COLUMN)
        return cols

    def _is_boolean_household_column(self, col_name: str) -> bool:
        if col_name in self.household_fields:
            return self.household_fields[col_name][1] is validate_boolean
        return False

    def _normalize_conflict_value(self, col_name: str, value: Any) -> str:
        if self._is_boolean_household_column(col_name):
            parsed = parse_boolean(value)
            if parsed is not None:
                return "TRUE" if parsed else "FALSE"
        return str(value).strip()

    @staticmethod
    def _collect_duplicate_unicef_id_errors(row_numbers_by_uid: dict[str, list[int]]) -> list[str]:
        errors: list[str] = []
        counts = Counter({uid: len(rows) for uid, rows in row_numbers_by_uid.items()})
        for uid, count in counts.items():
            if count > 1:
                rows_list = ", ".join(str(r) for r in row_numbers_by_uid[uid])
                errors.extend(
                    f"Row: {row_num} - Duplicate unicef_id '{uid}' found on rows {rows_list}"
                    for row_num in row_numbers_by_uid[uid]
                )
        return errors

    @staticmethod
    def _collect_household_conflict_errors(
        hh_values: dict[tuple[Any, str], list[tuple[int, str]]],
        hh_unicef_ids: dict[Any, str],
    ) -> list[str]:
        errors: list[str] = []
        for (household_id, col_name), entries in hh_values.items():
            distinct_values = {val for _, val in entries}
            if len(distinct_values) > 1:
                rows_list = ", ".join(str(row_num) for row_num, _ in entries)
                hh_uid = hh_unicef_ids[household_id]
                errors.extend(
                    f"Row: {row_num} - Conflicting household value for {col_name} across rows "
                    f"{rows_list} (household {hh_uid})"
                    for row_num, _ in entries
                )
        return errors

    @staticmethod
    def _extract_unicef_id(row: tuple[Any, ...], uid_idx: int) -> str | None:
        raw_uid = row[uid_idx]
        if raw_uid is None:
            return None
        cleaned = str(raw_uid).strip()
        return cleaned or None

    def _fetch_individuals_by_unicef_id(self, unicef_ids: list[str]) -> dict[str, list[Individual]]:
        if not unicef_ids:
            return {}
        queryset = (
            Individual.objects.filter(
                unicef_id__in=unicef_ids,
                business_area=self.business_area,
                program=self.program,
            )
            .select_related(
                "household__currency",
                "household__country_origin",
                "household__admin1",
                "household__admin2",
                "household__admin3",
                "household__admin4",
                "household__facility__admin_area",
            )
            .prefetch_related(
                Prefetch("documents", queryset=Document.objects.select_related("country")),
                "accounts__account_type",
            )
        )
        grouped: dict[str, list[Individual]] = defaultdict(list)
        for individual in queryset:
            if individual.unicef_id:
                grouped[individual.unicef_id].append(individual)
        return grouped

    def _extract_chunk_rows(
        self,
        chunk: tuple[tuple[int, tuple[Any, ...]], ...],
        uid_idx: int,
    ) -> list[tuple[int, tuple[Any, ...], str]]:
        chunk_rows: list[tuple[int, tuple[Any, ...], str]] = []
        for row_index, row in chunk:
            normalized_row = tuple(normalize_excel_value(cell) for cell in row)
            unicef_id = self._extract_unicef_id(normalized_row, uid_idx)
            if unicef_id is not None:
                chunk_rows.append((row_index, normalized_row, unicef_id))
        return chunk_rows

    def validate(self, sheet: Worksheet, headers: list[str]) -> list[str]:
        header_errors = self.validate_headers(headers)
        if header_errors:
            return header_errors

        errors: list[str] = []
        uid_idx = headers.index("unicef_id")
        hh_conflict_cols = self._get_household_conflict_columns(headers)
        admin_field_names = [field for field in ADMIN_LEVEL_BY_FIELD if field in self.household_fields]
        row_numbers_by_uid: dict[str, list[int]] = defaultdict(list)
        hh_values: dict[tuple[Any, str], list[tuple[int, str]]] = defaultdict(list)
        hh_unicef_ids: dict[Any, str] = {}
        hh_admin_values: dict[Any, dict[str, Any]] = defaultdict(dict)
        hh_admin_existing: dict[Any, dict[str, Area | None]] = {}
        hh_admin_rows: dict[Any, dict[str, list[int]]] = defaultdict(lambda: defaultdict(list))
        hh_admin_any_rows: dict[Any, set[int]] = defaultdict(set)

        rows_with_index = enumerate(sheet.iter_rows(min_row=2, values_only=True), start=2)
        for chunk in batched(rows_with_index, self.batch_size, strict=False):
            first_row_index = chunk[0][0]
            self.print_message(
                f"Validating row {first_row_index - 2}"
                f" to {min(first_row_index - 2 + self.batch_size, sheet.max_row - 1)} Indivduals"
            )
            for row_index, row in chunk:
                if self._extract_unicef_id(row, uid_idx) is None and any(cell not in (None, "") for cell in row):
                    errors.append(f"Row: {row_index} - unicef_id is missing")
            chunk_rows = self._extract_chunk_rows(chunk, uid_idx)
            individuals_by_uid = self._fetch_individuals_by_unicef_id([uid for _, _, uid in chunk_rows])
            for row_index, row, unicef_id in chunk_rows:
                row_numbers_by_uid[unicef_id].append(row_index)
                matched = individuals_by_uid.get(unicef_id, [])
                if not matched:
                    errors.append(f"Row: {row_index} - Individual with unicef_id {unicef_id} not found")
                    continue
                if len(matched) > 1:
                    errors.append(f"Row: {row_index} - Multiple individuals with unicef_id {unicef_id} found")
                    continue
                individual = matched[0]
                household = individual.household
                if household is None:
                    errors.append(f"Row: {row_index} - Household not found for individual with unicef_id {unicef_id}")
                    continue
                hh_unicef_ids[household.id] = household.unicef_id or str(household.id)
                for col_name in hh_conflict_cols:
                    cell_val = row[headers.index(col_name)]
                    if cell_val is not None and cell_val != "":
                        hh_values[(household.id, col_name)].append(
                            (row_index, self._normalize_conflict_value(col_name, cell_val))
                        )
                for field_name in admin_field_names:
                    admin_value = row[headers.index(field_name)]
                    if admin_value is None or admin_value == "":
                        continue
                    hh_admin_existing.setdefault(household.id, get_household_admin_areas(household))
                    hh_admin_values[household.id].setdefault(field_name, admin_value)
                    hh_admin_rows[household.id][field_name].append(row_index)
                    hh_admin_any_rows[household.id].add(row_index)
                field_errors, row_errors = self._validate_row_dict(row, headers, individual, household)
                errors.extend(f"Row: {row_index} - {error}" for error in field_errors.values())
                errors.extend(f"Row: {row_index} - {error}" for error in row_errors)

        errors.extend(
            self._collect_merged_admin_errors(hh_admin_values, hh_admin_existing, hh_admin_rows, hh_admin_any_rows)
        )
        errors.extend(self._collect_duplicate_unicef_id_errors(row_numbers_by_uid))
        errors.extend(self._collect_household_conflict_errors(hh_values, hh_unicef_ids))
        return errors

    def _collect_merged_admin_errors(
        self,
        hh_admin_values: dict[Any, dict[str, Any]],
        hh_admin_existing: dict[Any, dict[str, Area | None]],
        hh_admin_rows: dict[Any, dict[str, list[int]]],
        hh_admin_any_rows: dict[Any, set[int]],
    ) -> list[str]:
        errors: list[str] = []
        for household_id, admin_values in hh_admin_values.items():
            _, admin_errors = resolve_admin_areas(admin_values, hh_admin_existing[household_id], ctx=self.ctx)
            for field_name, message in admin_errors.items():
                rows = hh_admin_rows[household_id].get(field_name) or sorted(hh_admin_any_rows[household_id])
                errors.extend(f"Row: {row_index} - {message}" for row_index in rows)
        return errors

    def validate_workbook(self) -> list[str]:
        try:
            workbook = load_workbook(filename=self.file_path, data_only=True)
        except (BadZipFile, InvalidFileException, OSError):
            return ["Invalid or corrupted .xlsx file"]
        sheet = workbook.active
        headers = [cell.value for cell in sheet[1]]
        return self.validate(sheet, headers)

    def handle_household_update(self, row: tuple[Any, ...], headers: list[str], household: Any) -> None:
        for field, (_name, _validator, handler) in self.household_fields.items():
            if _name in ADMIN_LEVEL_BY_FIELD:
                continue
            value = row[headers.index(field)]
            if handler is None:
                handled_value = value
            else:
                kwargs: dict[str, Any] = {}
                if _name == "facility" and FACILITY_ADMIN_P_CODE_COLUMN in headers:
                    kwargs["admin_p_code"] = row[headers.index(FACILITY_ADMIN_P_CODE_COLUMN)]
                handled_value = handler(
                    value, field, household, self.business_area, self.program, ctx=self.ctx, **kwargs
                )
            if self.ignore_empty_values and (handled_value is None or handled_value == ""):
                continue
            setattr(household, _name, handled_value)

    def handle_individual_update(self, row: tuple[Any, ...], headers: list[str], individual: Individual) -> None:
        for field, (_name, _validator, handler) in self.individual_fields.items():
            value = row[headers.index(field)]
            handled_value = (
                value
                if handler is None
                else handler(value, field, individual, self.business_area, self.program, ctx=self.ctx)
            )
            if self.ignore_empty_values and (handled_value is None or handled_value == ""):
                continue
            setattr(individual, _name, handled_value)

    def handle_individual_flex_update(self, row: tuple[Any, ...], headers: list[str], individual: Individual) -> None:
        for field, (name, _validator, handler) in self.individual_flex_fields.items():
            value = row[headers.index(field)]
            handled_value = handler(value, field, individual, self.business_area, self.program, ctx=self.ctx)
            if self.ignore_empty_values and (handled_value is None or handled_value == ""):
                continue
            individual.flex_fields[name] = handled_value

    def handle_household_flex_update(self, row: tuple[Any, ...], headers: list[str], household: Household) -> None:
        for field, (name, _validator, handler) in self.household_flex_fields.items():
            value = row[headers.index(field)]
            handled_value = handler(value, field, household, self.business_area, self.program, ctx=self.ctx)
            if self.ignore_empty_values and (handled_value is None or handled_value == ""):
                continue
            household.flex_fields[name] = handled_value

    def handle_documents_update(
        self, row: tuple[Any, ...], headers: list[str], individual: Individual
    ) -> tuple[list, list]:
        documents_to_update = []
        documents_to_create = []
        if self.document_fields is None:
            return documents_to_update, documents_to_create
        for number_column_name, country_column_name in self.document_fields:
            document_type = self.document_types.get(number_column_name)
            document_number = row[headers.index(number_column_name)]
            document_country = row[headers.index(country_column_name)]
            if self.ignore_empty_values and (document_number is None or document_number == ""):
                continue
            country = self.countries[document_country]
            document = None
            for doc in individual.documents.all():
                if doc.type_id == document_type.id:
                    document = doc
                    break
            if document:
                document.document_number = document_number
                document.status = Document.STATUS_PENDING
                document.country = country
                documents_to_update.append(document)
            else:
                documents_to_create.append(
                    Document(
                        individual=individual,
                        type=document_type,
                        document_number=document_number,
                        country=country,
                        rdi_merge_status="MERGED",
                    )
                )
        return documents_to_update, documents_to_create

    def get_all_account_columns(
        self, account_type: str, headers: list[str], columns_to_ignore: list[str]
    ) -> list[tuple[str, str]]:
        prefix = f"account__{account_type}__"
        prefix_len = len(prefix)
        return [(x, x[prefix_len:]) for x in headers if x.startswith(prefix) and x not in columns_to_ignore]

    def handle_account_update(self, row: tuple[Any, ...], headers: list[str], individual: Individual) -> None:
        individual_accounts = individual.accounts.all()
        for account_type, account_columns_mapping in self.account_data_fields.items():
            account_type_instance = self.delivery_mechanisms_account_types.get(account_type)

            single_data_object = next(
                (d for d in individual_accounts if str(d.account_type.key) == str(account_type)),
                None,
            )
            columns_from_header = self.get_all_account_columns(
                account_type, headers, [x for x, y in account_columns_mapping]
            )  # this gets columns starting with account__{account_type}__ and not in the mapping
            all_account_fields = []
            all_account_fields.extend(account_columns_mapping)
            all_account_fields.extend(columns_from_header)
            changed = False
            for column_name, field_name in all_account_fields:
                if column_name == f"account__{account_type}__*":
                    continue
                if column_name in headers:
                    value = row[headers.index(column_name)]
                    if self.ignore_empty_values and (value is None or value == ""):
                        continue
                    if single_data_object is None:
                        single_data_object = Account(
                            individual=individual,
                            account_type=account_type_instance,
                            rdi_merge_status=Account.MERGED,
                        )
                        changed = True
                    if field_name == "number":
                        if single_data_object.number != value:
                            single_data_object.number = value
                            changed = True
                        continue
                    if field_name == "financial_institution":
                        financial_institution_id = _parse_strict_integer(value)
                        if single_data_object.financial_institution_id != financial_institution_id:
                            single_data_object.financial_institution_id = financial_institution_id
                            changed = True
                        continue
                    if single_data_object.data.get(field_name) != value:
                        single_data_object.data[field_name] = value
                        changed = True
            if single_data_object is not None and changed:
                single_data_object.save()
                single_data_object.update_unique_field()

    def handle_update(self, sheet: Worksheet, headers: list[str]) -> list[str]:
        individual_ids: list[str] = []
        household_fields_to_update = ["flex_fields"]
        individual_fields_to_update = ["flex_fields"]
        document_fields_to_update = ["document_number", "status", "country"]
        admin_field_names = [field for field in ADMIN_LEVEL_BY_FIELD if field in self.household_fields]
        if self.household_fields:
            household_fields_to_update.extend(
                field for _, (field, _, _) in self.household_fields.items() if field not in ADMIN_LEVEL_BY_FIELD
            )
        selected_ind_fields = [field for _, (field, _, _) in self.individual_fields.items()]
        if selected_ind_fields:
            individual_fields_to_update.extend(selected_ind_fields)
        updates_phone = bool({"phone_no", "phone_no_alternative"}.intersection(selected_ind_fields))
        if updates_phone:
            individual_fields_to_update.extend(["phone_no_valid", "phone_no_alternative_valid"])

        individuals_to_update: list[Individual] = []
        households_by_id: dict[Any, Household] = {}
        documents_to_update: list[Document] = []
        documents_to_create: list[Document] = []
        pending_admin_updates: dict[Any, tuple[Household, dict[str, Any]]] = {}
        uid_idx = headers.index("unicef_id")

        rows_with_index = enumerate(sheet.iter_rows(min_row=2, values_only=True), start=2)
        for chunk in batched(rows_with_index, self.batch_size, strict=False):
            first_row_index = chunk[0][0]
            self.print_message(
                f"Updating row {first_row_index - 2}"
                f" to {min(first_row_index - 2 + self.batch_size, sheet.max_row - 1)} Individuals"
            )
            chunk_rows = self._extract_chunk_rows(chunk, uid_idx)
            individuals_by_uid = self._fetch_individuals_by_unicef_id([uid for _, _, uid in chunk_rows])
            for _row_index, row, unicef_id in chunk_rows:
                individual = self._get_unique_individual(individuals_by_uid, unicef_id)
                individual_ids.append(str(individual.id))
                household = individual.household
                if household is None:
                    raise ValueError(f"Household not found for individual with unicef_id {unicef_id}")
                household = households_by_id.setdefault(household.id, household)
                self._collect_pending_admin_values(row, headers, admin_field_names, household, pending_admin_updates)
                self.handle_household_update(row, headers, household)
                self.handle_individual_update(row, headers, individual)
                if updates_phone:
                    calculate_phone_numbers_validity(individual)
                self.handle_individual_flex_update(row, headers, individual)
                self.handle_household_flex_update(row, headers, household)
                (
                    documents_to_update_part,
                    documents_to_create_part,
                ) = self.handle_documents_update(row, headers, individual)
                documents_to_update.extend(documents_to_update_part)
                documents_to_create.extend(documents_to_create_part)
                self.handle_account_update(row, headers, individual)
                individuals_to_update.append(individual)
            if individuals_to_update:
                self.batch_update(
                    document_fields_to_update=document_fields_to_update,
                    documents_to_create=documents_to_create,
                    documents_to_update=documents_to_update,
                    household_fields_to_update=household_fields_to_update,
                    households_to_update=list(households_by_id.values()),
                    individual_fields_to_update=individual_fields_to_update,
                    individuals_to_update=individuals_to_update,
                )
            households_by_id.clear()
        self._apply_pending_admin_updates(pending_admin_updates)
        return individual_ids

    @staticmethod
    def _get_unique_individual(individuals_by_uid: dict[str, list[Individual]], unicef_id: str) -> Individual:
        matched = individuals_by_uid.get(unicef_id, [])
        if not matched:
            raise ValueError(f"Individual with unicef_id {unicef_id} not found")
        if len(matched) > 1:
            raise ValueError(f"Multiple individuals with unicef_id {unicef_id} found")
        return matched[0]

    @staticmethod
    def _collect_pending_admin_values(
        row: tuple[Any, ...],
        headers: list[str],
        admin_field_names: list[str],
        household: Household,
        pending_admin_updates: dict[Any, tuple[Household, dict[str, Any]]],
    ) -> None:
        for field_name in admin_field_names:
            admin_value = row[headers.index(field_name)]
            if admin_value is not None and admin_value != "":
                _, admin_values = pending_admin_updates.setdefault(household.id, (household, {}))
                admin_values.setdefault(field_name, admin_value)

    def _apply_pending_admin_updates(
        self,
        pending_admin_updates: dict[Any, tuple[Household, dict[str, Any]]],
    ) -> None:
        if not pending_admin_updates:
            return
        households_to_save: list[Household] = []
        for household, admin_values in pending_admin_updates.values():
            effective_areas, _errors = resolve_admin_areas(
                admin_values, get_household_admin_areas(household), ctx=self.ctx
            )
            deepest_area = next(
                (effective_areas[field] for field in reversed(list(ADMIN_LEVEL_BY_FIELD)) if effective_areas[field]),
                None,
            )
            if deepest_area is not None:
                household.set_admin_areas(deepest_area, save=False)
            else:
                for field_name, area in effective_areas.items():
                    setattr(household, field_name, area)
            households_to_save.append(household)
        Household.objects.bulk_update(households_to_save, list(ADMIN_LEVEL_BY_FIELD))
        populate_index(
            Household.objects.filter(id__in=list(pending_admin_updates)),
            get_household_doc(str(self.program.id)),
        )

    def batch_update(
        self,
        **kwargs: Any,
    ) -> None:
        document_fields_to_update: list = kwargs.get("document_fields_to_update", [])
        documents_to_create: list = kwargs.get("documents_to_create", [])
        documents_to_update: list = kwargs.get("documents_to_update", [])
        household_fields_to_update: list = kwargs.get("household_fields_to_update", [])
        households_to_update: list = kwargs.get("households_to_update", [])
        individual_fields_to_update: list = kwargs.get("individual_fields_to_update", [])
        individuals_to_update: list = kwargs.get("individuals_to_update", [])
        Document.objects.bulk_update(documents_to_update, document_fields_to_update)
        Document.objects.bulk_create(documents_to_create)
        Household.objects.bulk_update(households_to_update, household_fields_to_update)
        Individual.objects.bulk_update(individuals_to_update, individual_fields_to_update)
        populate_index(
            Individual.objects.filter(id__in=[individual.id for individual in individuals_to_update]),
            get_individual_doc(str(self.program.id)),
        )
        populate_index(
            Household.objects.filter(id__in=[household.id for household in households_to_update]),
            get_household_doc(str(self.program.id)),
        )
        documents_to_update.clear()
        documents_to_create.clear()
        households_to_update.clear()
        individuals_to_update.clear()

    def schedule_population_recalculation(self, individual_ids: list[str]) -> None:
        """Queue one deduplicated recalculation job for all households touched by the update.

        Runs as a separate pass after the whole update loop, so the job count does not
        depend on the batch size and households spanning batches are not recalculated twice.
        """
        updates_recalculation_input = RECALCULATION_INDIVIDUAL_FIELDS.intersection(
            field for field, _, _ in self.individual_fields.values()
        ) or set(KAB_SOURCE_FIELDS).intersection(field for field, _, _ in self.household_fields.values())
        if not updates_recalculation_input:
            return
        household_ids = sorted(
            {
                str(household_id)
                for household_id in Individual.objects.filter(
                    id__in=individual_ids, household_id__isnull=False
                ).values_list("household_id", flat=True)
            }
        )
        # An empty list must never reach the task — the action treats it as a no-op guard.
        if household_ids:
            recalculate_population_fields_async_task(household_ids=household_ids, program_id=str(self.program.id))
        if "relationship" in updates_recalculation_input:
            adjust_program_size(self.program)

    def get_excel_value(self, value: Any) -> Any:
        return get_generator_handler(value)(value)

    def _get_household_row_values(self, household: Any) -> list[Any]:
        values: list[Any] = []
        for field_data in self.household_fields.values():
            value = getattr(household, field_data[0])
            values.append(self.get_excel_value(value))
            if field_data[0] == "facility":
                admin_p_code = value.admin_area.p_code if value is not None else None
                values.append(self.get_excel_value(admin_p_code))
        return values

    def get_individual_row(self, individual: Individual) -> list[Any]:
        row = [individual.unicef_id]
        household = individual.household
        row += [
            self.get_excel_value(getattr(individual, field_data[0])) for field_data in self.individual_fields.values()
        ]
        row += [
            self.get_excel_value(individual.flex_fields.get(field_data[0]))
            for field_data in self.individual_flex_fields.values()
        ]
        row += self._get_household_row_values(household)
        row += [
            self.get_excel_value(household.flex_fields.get(field_data[0]))
            for field_data in self.household_flex_fields.values()
        ]
        all_documents = individual.documents.all()
        for document_no_column, _ in self.document_fields:
            document = [x for x in all_documents if x.type_id == self.document_types[document_no_column].id]
            if len(document) > 1:
                raise ValueError("Multiple documents found")
            if len(document) == 1:
                row.append(document[0].document_number)
                row.append(document[0].country.name)
            else:
                row.append(None)
                row.append(None)
        all_wallets = individual.accounts.all()
        for account_type, data_fields in self.account_data_fields.items():
            wallet = [x for x in all_wallets if x.account_type.key == account_type]
            if len(wallet) > 1:
                raise ValueError("Multiple wallets found")
            if len(wallet) == 1:
                account_values = {
                    "number": wallet[0].number,
                    "financial_institution": wallet[0].financial_institution_id,
                }
                for _, field_name in data_fields:
                    value = account_values.get(field_name, wallet[0].data.get(field_name))
                    row.append(self.get_excel_value(value))
            else:
                for _ in data_fields:
                    row.append(None)
        return row

    def generate_xlsx_template(self) -> BytesIO:
        columns = self.get_template_columns()
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(columns)

        unicef_ids = [uid.strip() for uid in (self.universal_update.unicef_ids or "").split(",") if uid.strip()]
        requested_ids = list(dict.fromkeys(unicef_ids))
        grouped = self._fetch_individuals_by_unicef_id(requested_ids)
        individuals = [individual for uid in requested_ids for individual in grouped.get(uid, [])]
        individuals_length = len(individuals)

        for index, individual in enumerate(individuals):
            if (index) % self.batch_size == 0:
                self.print_message(f"Generating row {index} to {min(index + self.batch_size, individuals_length)}")
            row_data = self.get_individual_row(individual)
            ws.append(row_data)

        output = BytesIO()
        wb.save(output)
        output.seek(0)

        self.print_message("Generating Finished")
        return output

    @transaction.atomic
    def execute(self, *, skip_validation: bool = False) -> None:
        try:
            workbook = load_workbook(filename=self.file_path, data_only=True)
        except (BadZipFile, InvalidFileException, OSError):
            self.universal_update.save_log_lines(["Validation failed", "Invalid or corrupted .xlsx file"])
            return
        sheet = workbook.active
        headers = [cell.value for cell in sheet[1]]
        if not skip_validation:
            errors = self.validate(sheet, headers)
            if errors:
                self.universal_update.save_log_lines(["Validation failed", *errors])
                return
            self.print_message("Validation successful")
        processed_individuals_ids = self.handle_update(sheet, headers)
        self.schedule_population_recalculation(processed_individuals_ids)
        if self.deduplicate_es:
            self.print_message("Deduplicating individuals Elasticsearch")
            DeduplicateTask(self.business_area.slug, self.program.id).deduplicate_individuals_against_population(
                Individual.objects.filter(id__in=processed_individuals_ids)
            )
        if self.deduplicate_documents:
            self.print_message("Deduplicating documents")
            HardDocumentDeduplication().deduplicate(
                Document.objects.filter(
                    individual__id__in=processed_individuals_ids,
                    status=Document.STATUS_PENDING,
                ),
                program=self.program,
            )

        self.print_message("Update successful")
