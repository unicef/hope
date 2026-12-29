"""Tests for program admin functionality."""

from datetime import timedelta
from io import BytesIO
import json
from typing import Any
from unittest.mock import MagicMock, patch
import uuid
import zipfile

from concurrency.forms import get_signer
from django.contrib.admin import AdminSite
from django.contrib.admin.options import get_content_type_for_model
from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.forms.models import model_to_dict
from django.test import Client, RequestFactory
from django.urls import reverse
from django.utils import timezone
import pytest
from rest_framework import status

from extras.test_utils.factories import (
    AreaFactory,
    AreaTypeFactory,
    BeneficiaryGroupFactory,
    BusinessAreaFactory,
    DataCollectingTypeFactory,
    FileTempFactory,
    IndividualFactory,
    PartnerFactory,
    PayeeTypeFactory,
    PaymentPlanFactory,
    ProgramFactory,
    RegistrationDataImportFactory,
    RoleAssignmentFactory,
    UserFactory,
)
from hope.admin.beneficiary_group import BeneficiaryGroupForm
from hope.admin.program import (
    ProgramAdmin,
    bulk_upload_individuals_photos_action,
    is_cw_merge_queue_retry_enabled,
)
from hope.models import (
    AdminAreaLimitedTo,
    Area,
    AreaType,
    BeneficiaryGroup,
    BusinessArea,
    DataCollectingType,
    FileTemp,
    Partner,
    PayeeType,
    PaymentList,
    PaymentPlan,
    Program,
    RegistrationDataImport,
    RoleAssignment,
    User,
)

pytestmark = pytest.mark.django_db


def _program_form_data(program: Program, **overrides: object) -> dict:
    data = model_to_dict(program)
    data["collision_detector"] = program._meta.get_field("collision_detector").value_to_string(program)
    version = data.get("version")
    if version is not None:
        signed = get_signer().sign(version)
        data["version"] = signed if signed is not None else ""
    data.update(overrides)
    return data


@pytest.fixture
def user(db: Any) -> User:
    return UserFactory(username="adminuser", is_staff=True, is_superuser=True)


@pytest.fixture
def business_area(db: Any) -> BusinessArea:
    return BusinessAreaFactory(name="Afghanistan", slug="afghanistan")


@pytest.fixture
def program(business_area: BusinessArea) -> Program:
    return ProgramFactory(business_area=business_area)


@pytest.fixture
def program_with_target_population_plan_choices(program: Program) -> tuple[PaymentPlan, PaymentPlan, PaymentPlan]:
    cycle = program.cycles.first()
    regular = PaymentPlanFactory(cycle=cycle)
    locked = PaymentPlanFactory(cycle=cycle, status=PaymentPlan.Status.LOCKED)
    linked = PaymentPlanFactory(
        cycle=cycle,
        plan_type=PaymentList.PlanType.TOP_UP,
        source_payment_plan=regular,
    )
    return regular, locked, linked


def test_admin_create_target_population_offers_only_open_regular_plans(
    admin_client: Client,
    program: Program,
    program_with_target_population_plan_choices: tuple[PaymentPlan, PaymentPlan, PaymentPlan],
) -> None:
    regular, locked, linked = program_with_target_population_plan_choices
    url = reverse("admin:program_program_create_target_population_from_list", args=[program.pk])

    response = admin_client.get(url)

    assert response.status_code == 200
    plans_by_cycle = json.loads(response.context_data["payment_plans_by_cycle_json"])
    offered_ids = {plan["id"] for plan in plans_by_cycle[str(regular.cycle_id)]}
    assert str(regular.pk) in offered_ids
    assert str(locked.pk) not in offered_ids
    assert str(linked.pk) not in offered_ids


@pytest.fixture
def area_type(db: Any) -> AreaType:
    return AreaTypeFactory(name="State1", area_level=1)


@pytest.fixture
def admin_area1(business_area: BusinessArea, area_type: AreaType) -> Area:
    return AreaFactory(
        name=f"{business_area.slug} city 1",
        p_code=f"{business_area.slug} 1",
        area_type=area_type,
    )


@pytest.fixture
def admin_area2(business_area: BusinessArea, area_type: AreaType) -> Area:
    return AreaFactory(
        name=f"{business_area.slug} city 2",
        p_code=f"{business_area.slug} 2",
        area_type=area_type,
    )


@pytest.fixture
def admin_area3(business_area: BusinessArea, area_type: AreaType) -> Area:
    return AreaFactory(
        name=f"{business_area.slug} city 3",
        p_code=f"{business_area.slug} 3",
        area_type=area_type,
    )


@pytest.fixture
def unicef(db: Any) -> Partner:
    return PartnerFactory(name="UNICEF")


@pytest.fixture
def unicef_hq(unicef: Partner) -> Partner:
    return PartnerFactory(name="UNICEF HQ", parent=unicef)


@pytest.fixture
def partner_without_role(db: Any) -> Partner:
    return PartnerFactory(name="Partner without role")


@pytest.fixture
def partner_with_role(business_area: BusinessArea, program: Program) -> Partner:
    partner = PartnerFactory(name="Partner with role")
    RoleAssignment.objects.all().delete()
    RoleAssignmentFactory(
        partner=partner,
        program=program,
        business_area=business_area,
    )
    return partner


@pytest.fixture
def django_app_no_csrf(django_app_factory: Any) -> Any:
    return django_app_factory(csrf_checks=False)


@pytest.fixture
def area_limits_url(program: Program) -> str:
    return reverse("admin:program_program_area_limits", args=[program.pk])


@pytest.fixture
def incentive_payee_type(db: Any) -> PayeeType:
    return PayeeTypeFactory(name="Incentive Payee", gl_code="7700430")


@pytest.fixture
def frontline_worker_dct(incentive_payee_type: PayeeType) -> DataCollectingType:
    return DataCollectingTypeFactory(
        code="frontline_worker_cp", type=DataCollectingType.Type.SOCIAL, payee_type=incentive_payee_type
    )


@pytest.fixture
def incentive_payee_label(incentive_payee_type: PayeeType) -> BeneficiaryGroup:
    return BeneficiaryGroupFactory(name="Child Protection workers", payee_type=incentive_payee_type)


@pytest.fixture
def incentive_program(
    business_area: BusinessArea, frontline_worker_dct: DataCollectingType, incentive_payee_label: BeneficiaryGroup
) -> Program:
    return ProgramFactory(
        name="Incentive Programme",
        business_area=business_area,
        data_collecting_type=frontline_worker_dct,
        beneficiary_group=incentive_payee_label,
    )


@pytest.fixture
def program_on_household_beneficiary_group(household_beneficiary_group: BeneficiaryGroup) -> Program:
    return ProgramFactory(beneficiary_group=household_beneficiary_group)


@pytest.fixture
def two_photo_archive() -> SimpleUploadedFile:
    archive = BytesIO()
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("IND-1.jpg", b"first-image")
        zf.writestr("IND-2.jpg", b"second-image")
    return SimpleUploadedFile("photos.zip", archive.getvalue(), content_type="application/zip")


@pytest.fixture
def two_photo_upload_job(program: Program, business_area: BusinessArea, two_photo_archive: SimpleUploadedFile) -> Any:
    IndividualFactory(program=program, unicef_id="IND-1", business_area=business_area)
    IndividualFactory(program=program, unicef_id="IND-2", business_area=business_area)
    file_temp = FileTempFactory(
        object_id=str(program.pk),
        content_type=get_content_type_for_model(program),
        file=two_photo_archive,
    )
    job = MagicMock()
    job.config = {"file_id": str(file_temp.pk)}
    job.program = program
    job.errors = {}
    job.save = MagicMock()
    return job


def test_area_limits_get_request(
    django_app: Any,
    user: User,
    program: Program,
    business_area: BusinessArea,
    unicef_hq: Partner,
    partner_with_role: Partner,
    partner_without_role: Partner,
    admin_area1: Area,
    admin_area2: Area,
    admin_area3: Area,
    area_limits_url: str,
) -> None:
    response = django_app.get(area_limits_url, user=user)
    assert response.status_code == 200
    assert "program_area_formset" in response.context
    assert "business_area" in response.context
    assert "areas" in response.context
    assert list(response.context["areas"]) == list(
        Area.objects.filter(area_type__country__business_areas__id=program.business_area.id)
    )
    assert "partners" in response.context
    assert list(response.context["partners"]) == list(Partner.objects.filter(id=partner_with_role.id))
    assert "program" in response.context


def test_area_limits_post_request_create(
    django_app_no_csrf: Any,
    user: User,
    program: Program,
    unicef_hq: Partner,
    partner_with_role: Partner,
    partner_without_role: Partner,
    admin_area1: Area,
    admin_area2: Area,
    admin_area3: Area,
    area_limits_url: str,
) -> None:
    django_app_no_csrf.post(
        area_limits_url,
        user=user,
        params={
            "program_areas-TOTAL_FORMS": "1",
            "program_areas-INITIAL_FORMS": "0",
            "program_areas-0-partner": partner_with_role.id,
            "program_areas-0-areas": [admin_area1.id, admin_area2.id],
        },
    )

    assert AdminAreaLimitedTo.objects.filter(partner=partner_with_role, program=program).exists()
    assert list(AdminAreaLimitedTo.objects.get(partner=partner_with_role, program=program).areas.all()) == list(
        Area.objects.filter(id__in=[admin_area1.id, admin_area2.id])
    )


def test_area_limits_post_request_edit(
    django_app_no_csrf: Any,
    user: User,
    program: Program,
    unicef_hq: Partner,
    partner_with_role: Partner,
    partner_without_role: Partner,
    admin_area1: Area,
    admin_area2: Area,
    admin_area3: Area,
    area_limits_url: str,
) -> None:
    area_limit = AdminAreaLimitedTo.objects.create(partner=partner_with_role, program=program)
    area_limit.areas.set([admin_area1, admin_area2, admin_area3])
    django_app_no_csrf.post(
        area_limits_url,
        user=user,
        params={
            "program_areas-TOTAL_FORMS": "1",
            "program_areas-INITIAL_FORMS": "1",
            "program_areas-0-partner": partner_with_role.id,
            "program_areas-0-areas": [admin_area1.id],
        },
    )
    assert AdminAreaLimitedTo.objects.filter(partner=partner_with_role, program=program).exists()
    assert list(AdminAreaLimitedTo.objects.get(partner=partner_with_role, program=program).areas.all()) == list(
        Area.objects.filter(id__in=[admin_area1.id])
    )


def test_area_limits_post_request_delete(
    django_app_no_csrf: Any,
    user: User,
    program: Program,
    unicef_hq: Partner,
    partner_with_role: Partner,
    partner_without_role: Partner,
    admin_area1: Area,
    admin_area2: Area,
    admin_area3: Area,
    area_limits_url: str,
) -> None:
    area_limit = AdminAreaLimitedTo.objects.create(partner=partner_with_role, program=program)
    area_limit.areas.set([admin_area1, admin_area2, admin_area3])
    django_app_no_csrf.post(
        area_limits_url,
        user=user,
        params={
            "program_areas-TOTAL_FORMS": "1",
            "program_areas-INITIAL_FORMS": "1",
            "program_areas-0-partner": partner_with_role.id,
            "program_areas-0-areas": [],
            "program_areas-0-DELETE": True,
        },
    )
    assert not AdminAreaLimitedTo.objects.filter(partner=partner_with_role, program=program).exists()


def test_bulk_upload_individuals_photos_schedules_job(
    business_area: BusinessArea,
) -> None:
    program = ProgramFactory(business_area=business_area)
    request = RequestFactory().post("/admin/program/bulk-upload")
    request.user = UserFactory(is_staff=True, is_superuser=True)

    form_mock = MagicMock()
    upload = SimpleUploadedFile("photos.zip", b"zip-bytes", content_type="application/zip")
    form_mock.cleaned_data = {"file": upload}
    form_mock.is_valid.return_value = True

    admin_instance = ProgramAdmin(Program, AdminSite())
    admin_instance.get_common_context = MagicMock(return_value={"original": program})
    admin_instance.message_user = MagicMock()

    file_temp = MagicMock(pk="filepk")
    job = MagicMock(pk=789)
    job.queue = MagicMock()

    with (
        patch("hope.admin.program.BulkUploadIndividualsPhotosForm", return_value=form_mock) as form_cls,
        patch("hope.admin.program.FileTemp") as file_temp_cls,
        patch("hope.admin.program.AsyncJob") as async_job_cls,
    ):
        file_temp_cls.objects.create.return_value = file_temp
        async_job_cls.queue_task.return_value = job

        handler = admin_instance.bulk_upload_individuals_photos
        response = handler.__call__(admin_instance, request, program.pk)

    form_cls.assert_called_once()
    file_temp_cls.objects.create.assert_called_once_with(
        object_id=program.pk,
        content_type=get_content_type_for_model(program),
        file=upload,
    )
    async_job_cls.queue_task.assert_called_once()
    admin_instance.message_user.assert_called()
    assert response.status_code == 200


def test_bulk_upload_individuals_photos_action_updates_photos(
    business_area: BusinessArea,
) -> None:
    program = ProgramFactory(business_area=business_area)
    individual = IndividualFactory(program=program, unicef_id="IND-123", business_area=business_area)

    archive = BytesIO()
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("IND-123.jpg", b"image-bytes")
        zf.writestr("IND-999.jpg", b"missing-bytes")

    uploaded = SimpleUploadedFile("photos.zip", archive.getvalue(), content_type="application/zip")
    file_temp = FileTemp.objects.create(
        object_id=str(program.pk),
        content_type=get_content_type_for_model(program),
        file=uploaded,
    )

    job = MagicMock()
    job.config = {"file_id": str(file_temp.pk)}
    job.program = program
    job.errors = {}
    job.save = MagicMock()

    updated = bulk_upload_individuals_photos_action(job)

    individual.refresh_from_db()
    assert updated == 1
    assert individual.photo.name.startswith(
        f"{program.start_date.year}/{program.business_area.slug}/{program.code}/IND-123"
    )
    assert individual.photo.name.lower().endswith(".jpg")
    assert job.errors.get("missing_individuals") == ["IND-999.jpg"]
    job.save.assert_called_with(update_fields=["errors"])


def test_bulk_upload_individuals_photos_action_does_not_refetch_the_programme_per_photo(
    two_photo_upload_job: Any,
    django_assert_num_queries: Any,
) -> None:
    with django_assert_num_queries(14):
        updated = bulk_upload_individuals_photos_action(two_photo_upload_job)

    assert updated == 2


def test_check_index_button(django_app: Any, program: Program) -> None:
    user_with_perm = UserFactory(is_staff=True, is_superuser=False)
    perm = Permission.objects.get(codename="can_reindex_programs")
    user_with_perm.user_permissions.add(perm)
    url = reverse("admin:program_program_check_index", args=[program.pk])
    with patch("hope.admin.program.check_program_indexes", return_value=(True, "ok")) as mock_check:
        response = django_app.get(url, user=user_with_perm, expect_errors=True)
    mock_check.assert_called_once_with(str(program.id))
    assert response.status_code == status.HTTP_302_FOUND
    assert reverse("admin:program_program_change", args=[program.pk]) in response.location


def test_check_index_button_no_permission(django_app: Any, program: Program) -> None:
    user_no_perm = UserFactory(is_staff=True, is_superuser=False)
    url = reverse("admin:program_program_check_index", args=[program.pk])
    with patch("hope.admin.program.check_program_indexes") as mock_check:
        response = django_app.get(url, user=user_no_perm, expect_errors=True)
    mock_check.assert_not_called()
    assert response.status_code == status.HTTP_403_FORBIDDEN


def test_reindex_program_button_get_asks_for_confirmation(django_app: Any, program: Program) -> None:
    user_with_perm = UserFactory(is_staff=True, is_superuser=False)
    perm = Permission.objects.get(codename="can_reindex_programs")
    user_with_perm.user_permissions.add(perm)
    url = reverse("admin:program_program_reindex_program", args=[program.pk])
    with patch("hope.admin.program.rebuild_program_indexes_async_task") as mock_task:
        response = django_app.get(url, user=user_with_perm, expect_errors=True)
    mock_task.assert_not_called()
    assert response.status_code == 200
    assert "DESTRUCTIVE" in response.text


def test_reindex_program_button_confirmed_schedules_job(django_app_no_csrf: Any, program: Program) -> None:
    user_with_perm = UserFactory(is_staff=True, is_superuser=False)
    perm = Permission.objects.get(codename="can_reindex_programs")
    user_with_perm.user_permissions.add(perm)
    url = reverse("admin:program_program_reindex_program", args=[program.pk])
    with patch("hope.admin.program.rebuild_program_indexes_async_task") as mock_task:
        mock_task.return_value = MagicMock(pk=123)
        response = django_app_no_csrf.post(url, user=user_with_perm, expect_errors=True)
    mock_task.assert_called_once_with(str(program.id), owner=user_with_perm)
    assert response.status_code == 302
    assert reverse("admin:program_program_change", args=[program.pk]) in response.location


def test_reindex_program_button_warns_when_rebuild_already_running(django_app_no_csrf: Any, program: Program) -> None:
    superuser = UserFactory(is_staff=True, is_superuser=True)
    url = reverse("admin:program_program_reindex_program", args=[program.pk])
    with patch("hope.admin.program.rebuild_program_indexes_async_task") as mock_task:
        mock_task.return_value = None  # requeue's "already running" answer
        response = django_app_no_csrf.post(url, user=superuser, expect_errors=True)
    assert response.status_code == 302
    followed = response.follow()
    assert "already running" in followed.text


def test_reindex_program_button_no_permission(django_app: Any, program: Program) -> None:
    user_no_perm = UserFactory(is_staff=True, is_superuser=False)
    url = reverse("admin:program_program_reindex_program", args=[program.pk])
    with patch("hope.admin.program.rebuild_program_indexes_async_task") as mock_task:
        response = django_app.get(url, user=user_no_perm, expect_errors=True)
    mock_task.assert_not_called()
    assert response.status_code == status.HTTP_403_FORBIDDEN


@pytest.fixture
def cw_business_area(db: Any) -> BusinessArea:
    return BusinessAreaFactory(
        name="CW Only",
        slug="cw-only",
        ingest_source=BusinessArea.IngestSource.COUNTRY_WORKSPACE_ONLY,
    )


@pytest.fixture
def cw_program(cw_business_area: BusinessArea) -> Program:
    return ProgramFactory(name="CW Only Program", business_area=cw_business_area)


@pytest.fixture
def admin_client(user: User) -> Client:
    client = Client()
    client.force_login(user)
    return client


@pytest.mark.parametrize(
    ("ingest_source", "status", "has_cw_id", "expected"),
    [
        (BusinessArea.IngestSource.COUNTRY_WORKSPACE_ONLY, RegistrationDataImport.MERGE_ERROR, True, True),
        (BusinessArea.IngestSource.COUNTRY_WORKSPACE_ONLY, RegistrationDataImport.IMPORT_ERROR, True, True),
        (BusinessArea.IngestSource.COUNTRY_WORKSPACE_ONLY, RegistrationDataImport.MERGE_SCHEDULED, True, False),
        (BusinessArea.IngestSource.COUNTRY_WORKSPACE_ONLY, RegistrationDataImport.MERGED, True, False),
        (BusinessArea.IngestSource.ALL_EXCEPT_COUNTRY_WORKSPACE, RegistrationDataImport.MERGE_ERROR, True, False),
        # Legacy XLSX/Kobo leftovers cannot be retried, so the button must stay disabled for them.
        (BusinessArea.IngestSource.COUNTRY_WORKSPACE_ONLY, RegistrationDataImport.MERGE_ERROR, False, False),
        (BusinessArea.IngestSource.COUNTRY_WORKSPACE_ONLY, RegistrationDataImport.IMPORT_ERROR, False, False),
    ],
)
def test_is_cw_merge_queue_retry_enabled(ingest_source: str, status: str, has_cw_id: bool, expected: bool) -> None:
    business_area = BusinessAreaFactory(ingest_source=ingest_source)
    program = ProgramFactory(business_area=business_area)
    RegistrationDataImportFactory(
        business_area=business_area,
        program=program,
        status=status,
        country_workspace_id=str(uuid.uuid4()) if has_cw_id else None,
    )
    button = type("Button", (), {"original": program})()

    assert is_cw_merge_queue_retry_enabled(button) is expected


def test_is_cw_merge_queue_retry_disabled_when_no_failed_rdi(cw_program: Program) -> None:
    button = type("Button", (), {"original": cw_program})()

    assert is_cw_merge_queue_retry_enabled(button) is False


@pytest.mark.parametrize(
    "status",
    [RegistrationDataImport.MERGE_ERROR, RegistrationDataImport.IMPORT_ERROR],
)
def test_retry_cw_merge_queue_reschedules_failed_head(
    admin_client: Client,
    cw_business_area: BusinessArea,
    cw_program: Program,
    django_capture_on_commit_callbacks: Any,
    status: str,
) -> None:
    rdi = RegistrationDataImportFactory(
        business_area=cw_business_area,
        program=cw_program,
        status=status,
        country_workspace_id=str(uuid.uuid4()),
        error_message="boom",
        sentry_id="abc123",
    )

    url = reverse("admin:program_program_retry_cw_merge_queue", args=[cw_program.pk])
    with patch("hope.apps.registration_data.celery_tasks.rdi_dispatcher_task") as mock_dispatcher:
        with django_capture_on_commit_callbacks(execute=True):
            response = admin_client.get(url)

    assert response.status_code == 302
    rdi.refresh_from_db()
    assert rdi.status == RegistrationDataImport.MERGE_SCHEDULED
    assert rdi.error_message == ""
    assert rdi.sentry_id == ""
    mock_dispatcher.assert_called_once_with(cw_program)


def test_retry_cw_merge_queue_reschedules_oldest_failed(
    admin_client: Client,
    cw_business_area: BusinessArea,
    cw_program: Program,
    django_capture_on_commit_callbacks: Any,
) -> None:
    older = RegistrationDataImportFactory(
        business_area=cw_business_area,
        program=cw_program,
        status=RegistrationDataImport.MERGE_ERROR,
        country_workspace_id=str(uuid.uuid4()),
    )
    newer = RegistrationDataImportFactory(
        business_area=cw_business_area,
        program=cw_program,
        status=RegistrationDataImport.MERGE_ERROR,
        country_workspace_id=str(uuid.uuid4()),
    )
    # import_date is auto_now_add; force a deterministic arrival order.
    RegistrationDataImport.objects.filter(pk=older.pk).update(import_date=timezone.now() - timedelta(hours=1))

    url = reverse("admin:program_program_retry_cw_merge_queue", args=[cw_program.pk])
    with patch("hope.apps.registration_data.celery_tasks.rdi_dispatcher_task"):
        with django_capture_on_commit_callbacks(execute=True):
            response = admin_client.get(url)

    assert response.status_code == status.HTTP_302_FOUND
    older.refresh_from_db()
    newer.refresh_from_db()
    assert older.status == RegistrationDataImport.MERGE_SCHEDULED
    assert newer.status == RegistrationDataImport.MERGE_ERROR


def test_retry_cw_merge_queue_ignores_other_programme(
    admin_client: Client,
    cw_business_area: BusinessArea,
    cw_program: Program,
    django_capture_on_commit_callbacks: Any,
) -> None:
    other_program = ProgramFactory(name="Other CW Program", business_area=cw_business_area)
    target_rdi = RegistrationDataImportFactory(
        business_area=cw_business_area,
        program=cw_program,
        status=RegistrationDataImport.MERGE_ERROR,
        country_workspace_id=str(uuid.uuid4()),
    )
    other_rdi = RegistrationDataImportFactory(
        business_area=cw_business_area,
        program=other_program,
        status=RegistrationDataImport.MERGE_ERROR,
        country_workspace_id=str(uuid.uuid4()),
    )

    url = reverse("admin:program_program_retry_cw_merge_queue", args=[cw_program.pk])
    with patch("hope.apps.registration_data.celery_tasks.rdi_dispatcher_task") as mock_dispatcher:
        with django_capture_on_commit_callbacks(execute=True):
            response = admin_client.get(url)

    assert response.status_code == status.HTTP_302_FOUND
    target_rdi.refresh_from_db()
    other_rdi.refresh_from_db()
    assert target_rdi.status == RegistrationDataImport.MERGE_SCHEDULED
    assert other_rdi.status == RegistrationDataImport.MERGE_ERROR
    mock_dispatcher.assert_called_once_with(cw_program)


def test_retry_cw_merge_queue_skips_legacy_rdi_without_country_workspace_id(
    admin_client: Client,
    cw_business_area: BusinessArea,
    cw_program: Program,
    django_capture_on_commit_callbacks: Any,
) -> None:
    """Retry must not resurrect a pre-CW XLSX/Kobo RDI.

    Rescheduling one to MERGE_SCHEDULED makes it the queue head, and
    fetch_findings_and_merge_rdi refuses anything with a NULL country_workspace_id,
    so the queue would stall behind it instead of being retried.
    """
    legacy = RegistrationDataImportFactory(
        business_area=cw_business_area,
        program=cw_program,
        status=RegistrationDataImport.IMPORT_ERROR,
        country_workspace_id=None,
    )
    cw_rdi = RegistrationDataImportFactory(
        business_area=cw_business_area,
        program=cw_program,
        status=RegistrationDataImport.MERGE_ERROR,
        country_workspace_id=str(uuid.uuid4()),
    )
    # import_date is auto_now_add; the legacy import has to be the older one to be the head.
    RegistrationDataImport.objects.filter(pk=legacy.pk).update(import_date=timezone.now() - timedelta(hours=1))

    url = reverse("admin:program_program_retry_cw_merge_queue", args=[cw_program.pk])
    with patch("hope.apps.registration_data.celery_tasks.rdi_dispatcher_task") as mock_dispatcher:
        with django_capture_on_commit_callbacks(execute=True):
            response = admin_client.get(url)

    assert response.status_code == status.HTTP_302_FOUND
    legacy.refresh_from_db()
    cw_rdi.refresh_from_db()
    assert legacy.status == RegistrationDataImport.IMPORT_ERROR
    assert cw_rdi.status == RegistrationDataImport.MERGE_SCHEDULED
    mock_dispatcher.assert_called_once_with(cw_program)


def test_retry_cw_merge_queue_no_failed_rdi_does_nothing(
    admin_client: Client,
    cw_program: Program,
    django_capture_on_commit_callbacks: Any,
) -> None:
    url = reverse("admin:program_program_retry_cw_merge_queue", args=[cw_program.pk])
    with patch("hope.apps.registration_data.celery_tasks.rdi_dispatcher_task") as mock_dispatcher:
        with django_capture_on_commit_callbacks(execute=True):
            response = admin_client.get(url)

    assert response.status_code == status.HTTP_302_FOUND
    mock_dispatcher.assert_not_called()


def test_retry_cw_merge_queue_rejected_for_non_cw_business_area(
    admin_client: Client,
    business_area: BusinessArea,
    program: Program,
    django_capture_on_commit_callbacks: Any,
) -> None:
    rdi = RegistrationDataImportFactory(
        business_area=business_area, program=program, status=RegistrationDataImport.MERGE_ERROR
    )

    url = reverse("admin:program_program_retry_cw_merge_queue", args=[program.pk])
    with patch("hope.apps.registration_data.celery_tasks.rdi_dispatcher_task") as mock_dispatcher:
        with django_capture_on_commit_callbacks(execute=True):
            response = admin_client.get(url)

    assert response.status_code == 302
    rdi.refresh_from_db()
    assert rdi.status == RegistrationDataImport.MERGE_ERROR
    mock_dispatcher.assert_not_called()


def test_biometric_flag_readonly_on_non_cw_business_area() -> None:
    ba = BusinessAreaFactory(ingest_source=BusinessArea.IngestSource.ALL_EXCEPT_COUNTRY_WORKSPACE)
    program = ProgramFactory(business_area=ba)
    request = RequestFactory().get("/admin/program/program/")
    request.user = UserFactory(is_staff=True, is_superuser=True)
    admin_instance = ProgramAdmin(Program, AdminSite())

    assert "biometric_deduplication_enabled" in admin_instance.get_readonly_fields(request, program)


def test_biometric_flag_editable_on_cw_business_area() -> None:
    ba = BusinessAreaFactory(ingest_source=BusinessArea.IngestSource.COUNTRY_WORKSPACE_ONLY)
    program = ProgramFactory(business_area=ba)
    request = RequestFactory().get("/admin/program/program/")
    request.user = UserFactory(is_staff=True, is_superuser=True)
    admin_instance = ProgramAdmin(Program, AdminSite())

    assert "biometric_deduplication_enabled" not in admin_instance.get_readonly_fields(request, program)


def test_biometric_flag_editable_on_add_view_without_object() -> None:
    request = RequestFactory().get("/admin/program/program/add/")
    request.user = UserFactory(is_staff=True, is_superuser=True)
    admin_instance = ProgramAdmin(Program, AdminSite())

    assert "biometric_deduplication_enabled" not in admin_instance.get_readonly_fields(request, None)


def _program_add_form_data(
    business_area: BusinessArea,
    data_collecting_type: DataCollectingType,
    beneficiary_group: BeneficiaryGroup,
    **overrides: object,
) -> dict:
    data: dict[str, Any] = {
        "name": "Program added in admin",
        "code": "PRG1",
        "status": Program.DRAFT,
        "start_date": "2026-01-01",
        "end_date": "2026-12-31",
        "sector": Program.MULTI_PURPOSE,
        "budget": "1000000",
        "frequency_of_payments": Program.ONE_OFF,
        "scope": Program.SCOPE_UNICEF,
        "partner_access": Program.NONE_PARTNERS_ACCESS,
        "population_goal": 1000,
        "business_area": business_area.pk,
        "data_collecting_type": data_collecting_type.pk,
        "beneficiary_group": beneficiary_group.pk,
        "collision_detector": "hope.apps.program.collision_detectors.NoopCollisionDetector",
        "household_count": 0,
        "individual_count": 0,
        "reconciliation_window_in_days": 0,
        "is_visible": True,
        "cycles-TOTAL_FORMS": "0",
        "cycles-INITIAL_FORMS": "0",
        "Program_payment_plan_purposes-TOTAL_FORMS": "0",
        "Program_payment_plan_purposes-INITIAL_FORMS": "0",
    }
    data.update(overrides)
    return data


@pytest.fixture
def program_adder(db: Any) -> User:
    program_adder = UserFactory(username="program-adder", is_staff=True, is_superuser=False)
    program_adder.user_permissions.add(
        *Permission.objects.filter(
            codename__in=("add_program", "view_program"),
            content_type=get_content_type_for_model(Program),
        )
    )
    return program_adder


@pytest.fixture
def standard_data_collecting_type(db: Any) -> DataCollectingType:
    return DataCollectingTypeFactory(type=DataCollectingType.Type.STANDARD)


@pytest.fixture
def household_beneficiary_group(db: Any) -> BeneficiaryGroup:
    return BeneficiaryGroupFactory()


@pytest.fixture
def all_except_cw_business_area(db: Any) -> BusinessArea:
    return BusinessAreaFactory(ingest_source=BusinessArea.IngestSource.ALL_EXCEPT_COUNTRY_WORKSPACE)


def test_add_view_rejects_biometric_flag_on_non_cw_business_area(
    django_app_no_csrf: Any,
    program_adder: User,
    standard_data_collecting_type: DataCollectingType,
    household_beneficiary_group: BeneficiaryGroup,
    all_except_cw_business_area: BusinessArea,
) -> None:
    response = django_app_no_csrf.post(
        reverse("admin:program_program_add"),
        user=program_adder,
        params=_program_add_form_data(
            all_except_cw_business_area,
            standard_data_collecting_type,
            household_beneficiary_group,
            biometric_deduplication_enabled=True,
        ),
        expect_errors=True,
    )

    assert response.status_code == status.HTTP_200_OK
    assert "Biometric deduplication cannot be enabled" in response.text
    assert not Program.all_objects.filter(name="Program added in admin").exists()


def test_add_view_accepts_biometric_flag_on_cw_business_area(
    django_app_no_csrf: Any,
    program_adder: User,
    standard_data_collecting_type: DataCollectingType,
    household_beneficiary_group: BeneficiaryGroup,
    cw_business_area: BusinessArea,
) -> None:
    response = django_app_no_csrf.post(
        reverse("admin:program_program_add"),
        user=program_adder,
        params=_program_add_form_data(
            cw_business_area,
            standard_data_collecting_type,
            household_beneficiary_group,
            biometric_deduplication_enabled=True,
        ),
        expect_errors=True,
    )

    assert response.status_code == status.HTTP_302_FOUND
    assert Program.objects.get(name="Program added in admin").biometric_deduplication_enabled is True


def test_add_view_rejects_payee_label_of_other_payee_type(
    django_app_no_csrf: Any,
    program_adder: User,
    standard_data_collecting_type: DataCollectingType,
    incentive_payee_label: BeneficiaryGroup,
    cw_business_area: BusinessArea,
) -> None:
    response = django_app_no_csrf.post(
        reverse("admin:program_program_add"),
        user=program_adder,
        params=_program_add_form_data(cw_business_area, standard_data_collecting_type, incentive_payee_label),
        expect_errors=True,
    )

    assert response.status_code == status.HTTP_200_OK
    assert "Payee Label does not belong to the selected Payee Type." in response.text
    assert not Program.all_objects.filter(name="Program added in admin").exists()


def test_beneficiary_group_form_accepts_data_collecting_types_of_its_payee_type(
    incentive_payee_type: PayeeType, frontline_worker_dct: DataCollectingType
) -> None:
    form = BeneficiaryGroupForm(
        data={
            "name": "Child Protection workers",
            "group_label": "Worker",
            "group_label_plural": "Workers",
            "member_label": "Worker",
            "member_label_plural": "Workers",
            "payee_type": incentive_payee_type.pk,
            "data_collecting_types": [frontline_worker_dct.pk],
            "active": True,
        }
    )

    assert form.is_valid() is True


def test_beneficiary_group_form_rejects_data_collecting_types_of_other_payee_type(
    incentive_payee_type: PayeeType, standard_data_collecting_type: DataCollectingType
) -> None:
    form = BeneficiaryGroupForm(
        data={
            "name": "Child Protection workers",
            "group_label": "Worker",
            "group_label_plural": "Workers",
            "member_label": "Worker",
            "member_label_plural": "Workers",
            "payee_type": incentive_payee_type.pk,
            "data_collecting_types": [standard_data_collecting_type.pk],
            "active": True,
        }
    )

    assert form.is_valid() is False
    assert form.errors["data_collecting_types"] == ["Data Collecting Types must belong to the selected Payee Type"]


def test_beneficiary_group_form_rejects_changing_payee_type_of_label_used_by_programs(
    program_on_household_beneficiary_group: Program,
    household_beneficiary_group: BeneficiaryGroup,
    incentive_payee_type: PayeeType,
) -> None:
    form = BeneficiaryGroupForm(
        data={
            "name": household_beneficiary_group.name,
            "group_label": "Household",
            "group_label_plural": "Households",
            "member_label": "Individual",
            "member_label_plural": "Individuals",
            "payee_type": incentive_payee_type.pk,
            "active": True,
        },
        instance=household_beneficiary_group,
    )

    assert form.is_valid() is False
    assert form.errors["payee_type"] == ["Cannot change the Payee Type of a Payee Label used by programs"]


def test_changelist_shows_payee_type_of_program(django_app: Any, user: User, incentive_program: Program) -> None:
    response = django_app.get(reverse("admin:program_program_changelist"), user=user)

    assert response.status_code == status.HTTP_200_OK
    assert list(response.context["cl"].result_list) == [incentive_program]
    assert "Incentive Payee" in response.text


def test_changelist_filters_by_payee_type(
    django_app: Any, user: User, program: Program, incentive_program: Program, incentive_payee_type: PayeeType
) -> None:
    response = django_app.get(
        reverse("admin:program_program_changelist"),
        params={"data_collecting_type__payee_type__exact": str(incentive_payee_type.pk)},
        user=user,
    )

    assert response.status_code == status.HTTP_200_OK
    assert list(response.context["cl"].result_list) == [incentive_program]


def test_changelist_sorts_by_payee_type(
    django_app: Any, user: User, program: Program, incentive_program: Program
) -> None:
    response = django_app.get(reverse("admin:program_program_changelist"), params={"o": "8"}, user=user)

    assert response.status_code == status.HTTP_200_OK
    assert list(response.context["cl"].result_list) == [program, incentive_program]


def test_changelist_queryset_loads_payee_type_without_extra_query(
    user: User, incentive_program: Program, django_assert_num_queries: Any
) -> None:
    request = RequestFactory().get(reverse("admin:program_program_changelist"))
    request.user = user
    admin_instance = ProgramAdmin(Program, AdminSite())
    loaded_program = admin_instance.get_queryset(request).get(pk=incentive_program.pk)

    with django_assert_num_queries(0):
        payee_type = admin_instance.payee_type(loaded_program)

    assert payee_type.name == "Incentive Payee"


IDENTIFICATION_KEY_DETECTOR = "hope.apps.program.collision_detectors.IdentificationKeyCollisionDetector"


@pytest.fixture
def cw_only_business_area(db: Any) -> BusinessArea:
    return BusinessAreaFactory(ingest_source=BusinessArea.IngestSource.COUNTRY_WORKSPACE_ONLY)


def test_add_view_rejects_collision_detector_on_cw_only_business_area(
    django_app_no_csrf: Any,
    program_adder: User,
    standard_data_collecting_type: DataCollectingType,
    household_beneficiary_group: BeneficiaryGroup,
    cw_only_business_area: BusinessArea,
) -> None:
    response = django_app_no_csrf.post(
        reverse("admin:program_program_add"),
        user=program_adder,
        params=_program_add_form_data(
            cw_only_business_area,
            standard_data_collecting_type,
            household_beneficiary_group,
            collision_detector=IDENTIFICATION_KEY_DETECTOR,
        ),
        expect_errors=True,
    )

    assert response.status_code == status.HTTP_200_OK
    assert "Collision detection cannot be enabled" in response.text
    assert not Program.all_objects.filter(name="Program added in admin").exists()


def test_add_view_accepts_collision_detector_on_non_cw_business_area(
    django_app_no_csrf: Any,
    program_adder: User,
    standard_data_collecting_type: DataCollectingType,
    household_beneficiary_group: BeneficiaryGroup,
    all_except_cw_business_area: BusinessArea,
) -> None:
    django_app_no_csrf.post(
        reverse("admin:program_program_add"),
        user=program_adder,
        params=_program_add_form_data(
            all_except_cw_business_area,
            standard_data_collecting_type,
            household_beneficiary_group,
            collision_detector=IDENTIFICATION_KEY_DETECTOR,
        ),
    )

    assert Program.all_objects.filter(name="Program added in admin").exists()


@pytest.mark.parametrize(
    ("ingest_source", "detector", "expected_readonly"),
    [
        pytest.param(
            BusinessArea.IngestSource.COUNTRY_WORKSPACE_ONLY,
            "hope.apps.program.collision_detectors.NoopCollisionDetector",
            True,
            id="cw-only",
        ),
        pytest.param(
            BusinessArea.IngestSource.COUNTRY_WORKSPACE_ONLY,
            IDENTIFICATION_KEY_DETECTOR,
            False,
            id="cw-only-left-enabled-can-be-switched-off",
        ),
        pytest.param(
            BusinessArea.IngestSource.ALL_EXCEPT_COUNTRY_WORKSPACE,
            "hope.apps.program.collision_detectors.NoopCollisionDetector",
            False,
            id="non-cw",
        ),
    ],
)
def test_collision_detector_readonly_state(
    user: User, program: Program, ingest_source: str, detector: str, expected_readonly: bool
) -> None:
    BusinessArea.objects.filter(pk=program.business_area_id).update(ingest_source=ingest_source)
    Program.objects.filter(pk=program.pk).update(collision_detector=detector)
    request = RequestFactory().get("/")
    request.user = user

    readonly_fields = ProgramAdmin(Program, AdminSite()).get_readonly_fields(
        request, Program.objects.get(pk=program.pk)
    )

    assert ("collision_detector" in readonly_fields) is expected_readonly
