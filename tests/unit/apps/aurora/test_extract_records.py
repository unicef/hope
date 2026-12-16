import json
from unittest.mock import patch

import pytest

from extras.test_utils.factories import RecordFactory
from hope.apps.core.celery_tasks import async_job_task
from hope.contrib.aurora.celery_tasks import extract_records_async_task
from hope.contrib.aurora.models import Record
from hope.contrib.aurora.services.extract_record import extract
from hope.models import AsyncJob

pytestmark = pytest.mark.django_db

IMAGE_BASE64 = (
    "iVBORw0KGgoAAAANSUhEUgAAADIAAAAyCAIAAACRXR/mAAAAZklEQVR4nM3OMQEAMAyAMIZ/z52B/"
    "iUK8oYiSZIkSZIkSZIkSZIkSZIkSZIkSZIkSZIkSZIkSZIkSZIkSZIkSZIkSZIkSZIkSZIkSZIkSZI"
    "kSZIkSZIkSZIkSZIkSZIkSZIkrwO7D0GqAWPcq78HAAAAAElFTkSuQmCC"
)


@pytest.fixture
def record_fields() -> dict:
    return {
        "household": [
            {
                "residence_status_h_c": "non_host",
                "where_are_you_now": "",
                "admin1_h_c": "UA07",
                "admin2_h_c": "UA0702",
                "admin3_h_c": "UA0702001",
                "size_h_c": 5,
            }
        ],
        "individuals": [
            {
                "given_name_i_c": "\u041d\u0430\u0442\u0430\u043b\u0456\u044f",
                "family_name_i_c": "\u0421\u0430\u043f\u0456\u0433\u0430",
                "patronymic": "\u0410\u0434\u0430\u043c\u0456\u0432\u043d\u0430",
                "birth_date": "1983-09-24",
                "gender_i_c": "female",
                "relationship_i_c": "head",
                "disability_i_c": "y",
                "disabiliyt_recognize_i_c": "y",
                "phone_no_i_c": "0636060474",
                "q1": "",
                "tax_id_no_i_c": "123123123",
                "national_id_no_i_c_1": "",
                "international_passport_i_c": "",
                "drivers_license_no_i_c": "",
                "birth_certificate_no_i_c": "",
                "residence_permit_no_i_c": "",
                "role_i_c": "y",
                "bank_account_h_f": "y",
                "bank_name_h_f": "privatbank",
                "other_bank_name": "",
                "bank_account": 2356789789789789,
                "bank_account_number": "879789789",
                "debit_card_number_h_f": 9978967867666,
                "debit_card_number": "87987979789789",
                "email": "fake@email.com",
            }
        ],
    }


@pytest.fixture
def record_files() -> dict:
    return {
        "individuals": [
            {
                "disability_certificate_picture": IMAGE_BASE64,
                "birth_certificate_picture": IMAGE_BASE64,
            }
        ],
    }


@pytest.fixture
def record(record_fields: dict, record_files: dict) -> Record:
    return RecordFactory(
        data=None,
        fields=record_fields,
        files=json.dumps(record_files).encode(),
    )


def test_extract_to_data_field(record: Record) -> None:
    with patch("hope.contrib.aurora.celery_tasks.AsyncJob.queue", autospec=True):
        extract_records_async_task()
    job = AsyncJob.objects.latest("pk")
    async_job_task.run(job._meta.label_lower, job.pk, job.version)

    record.refresh_from_db()
    assert record.data


def test_extract_without_image(record: Record) -> None:
    with patch("hope.contrib.aurora.celery_tasks.AsyncJob.queue", autospec=True):
        extract_records_async_task()
    job = AsyncJob.objects.latest("pk")
    async_job_task.run(job._meta.label_lower, job.pk, job.version)

    record.refresh_from_db()
    assert record.data["individuals"] == [
        {
            "q1": "",
            "email": "fake@email.com",
            "role_i_c": "y",
            "birth_date": "1983-09-24",
            "gender_i_c": "female",
            "patronymic": "\u0410\u0434\u0430\u043c\u0456\u0432\u043d\u0430",
            "bank_account": 2356789789789789,
            "phone_no_i_c": "0636060474",
            "bank_name_h_f": "privatbank",
            "tax_id_no_i_c": "123123123",
            "disability_i_c": "y",
            "given_name_i_c": "\u041d\u0430\u0442\u0430\u043b\u0456\u044f",
            "family_name_i_c": "\u0421\u0430\u043f\u0456\u0433\u0430",
            "other_bank_name": "",
            "bank_account_h_f": "y",
            "relationship_i_c": "head",
            "debit_card_number": "87987979789789",
            "bank_account_number": "879789789",
            "national_id_no_i_c_1": "",
            "debit_card_number_h_f": 9978967867666,
            "drivers_license_no_i_c": "",
            "residence_permit_no_i_c": "",
            "birth_certificate_no_i_c": "",
            "disabiliyt_recognize_i_c": "y",
            "birth_certificate_picture": "::image::",
            "international_passport_i_c": "",
            "disability_certificate_picture": "::image::",
        }
    ]


def test_extract_counters(record: Record) -> None:
    with patch("hope.contrib.aurora.celery_tasks.AsyncJob.queue", autospec=True):
        extract_records_async_task()
    job = AsyncJob.objects.latest("pk")
    async_job_task.run(job._meta.label_lower, job.pk, job.version)

    record.refresh_from_db()
    assert record.data["w_counters"] == {
        "head": 1,
        "valid_taxid": 1,
        "valid_phones": 1,
        "valid_payment": 1,
        "collectors_num": 1,
        "individuals_num": 1,
        "birth_certificate": 1,
        "collector_bank_account": True,
        "disability_certificate_match": True,
    }


def test_extract_handles_non_dict_payload() -> None:
    record = RecordFactory(data=None, fields=[], files=b"{}")
    extract([record.pk])
    record.refresh_from_db()
    assert record.data["w_counters"]["individuals_num"] == 0


def test_extract_handles_individuals_as_dict() -> None:
    record = RecordFactory(
        data=None,
        fields={
            "individuals": {
                "a": {"relationship_i_c": "head", "role_i_c": "y", "phone_no_i_c": "1"},
            }
        },
        files=b"{}",
    )
    extract([record.pk])
    record.refresh_from_db()
    assert record.data["w_counters"]["individuals_num"] == 1
    assert record.data["w_counters"]["head"] == 1


def test_extract_handles_invalid_individuals_type() -> None:
    record = RecordFactory(data=None, fields={"individuals": "bad"}, files=b"{}")
    extract([record.pk])
    record.refresh_from_db()
    assert record.data["w_counters"]["individuals_num"] == 0


def test_extract_swallows_exception_by_default() -> None:
    record = RecordFactory(data=None, fields={"individuals": ["bad"]}, files=b"{}")
    extract([record.pk])
    record.refresh_from_db()
    assert record.data is None


def test_extract_raises_exception_when_requested() -> None:
    record = RecordFactory(data=None, fields={"individuals": ["bad"]}, files=b"{}")
    with pytest.raises(AttributeError):
        extract([record.pk], raise_exception=True)


def test_extract_handles_no_files() -> None:
    record = RecordFactory(data=None, fields={"individuals": []}, files=None)
    extract([record.pk])
    record.refresh_from_db()
    assert record.data["w_counters"]["individuals_num"] == 0


def test_extract_handles_storage() -> None:
    record = RecordFactory(
        data=None,
        fields={},
        files=None,
        storage=b'{"individuals": []}',
    )
    extract([record.pk])
    record.refresh_from_db()
    assert record.data["w_counters"]["individuals_num"] == 0


def test_record_model_helpers() -> None:
    record = RecordFactory(data=None, fields={}, files=b"{}")
    assert str(record) == f"{record.registration} - {record.source_id}"

    record.mark_as_invalid("bad")
    record.refresh_from_db()
    assert record.status == record.STATUS_ERROR
    assert record.error_message == "bad"

    record.mark_as_imported()
    record.refresh_from_db()
    assert record.status == record.STATUS_IMPORTED


def test_aurora_model_str_and_choices() -> None:
    from extras.test_utils.factories.aurora import OrganizationFactory, ProjectFactory, RegistrationFactory
    from hope.contrib.aurora.models import get_rdi_policy_choices, get_record_status_choices

    org = OrganizationFactory(name="Org")
    project = ProjectFactory(name="Proj", organization=org)
    registration = RegistrationFactory(name="Reg", project=project)

    assert str(org) == "Org"
    assert str(project) == "Proj"
    assert str(registration) == "Reg"
    assert get_rdi_policy_choices()
    assert get_record_status_choices()
