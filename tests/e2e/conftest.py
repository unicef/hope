import copy
import logging
import os
from pathlib import Path
import re
import time
from typing import Any, Generator

from django.conf import settings
from django.contrib.staticfiles.handlers import StaticFilesHandler
from django.test import override_settings
from flags.models import FlagState
import pytest

from extras.test_utils.factories import (
    BeneficiaryGroupFactory,
    DocumentTypeFactory,
    PayeeTypeFactory,
    RoleFactory,
    UserFactory,
)
from extras.test_utils.factories.geo import generate_small_areas_for_afghanistan_only
from hope.apps.account.permissions import Permissions
from hope.apps.core.management.commands.demo_data.core import CURRENCIES
from hope.models import (
    BusinessArea,
    Country,
    Currency,
    DataCollectingType,
    DocumentType,
    Partner,
    Role,
    RoleAssignment,
    User,
)

HERE = Path(__file__).resolve().parent
E2E_ROOT = HERE.parent

# Local build directory in the project root
BUILD_ROOT = E2E_ROOT / "build"
BUILD_ROOT.mkdir(exist_ok=True)

REPORT_DIRECTORY = BUILD_ROOT / "report"
REPORT_DIRECTORY.mkdir(parents=True, exist_ok=True)


@pytest.fixture(autouse=True)
def create_unicef_partner() -> None:
    unicef, _ = Partner.objects.get_or_create(name="UNICEF")
    Partner.objects.get_or_create(name=settings.UNICEF_HQ_PARTNER, parent=unicef)


@pytest.fixture(autouse=True)
def create_role_with_all_permissions() -> None:
    Role.objects.get_or_create(name="Role with all permissions")


@pytest.fixture(scope="session", autouse=True)
def cache_per_xdist_worker(worker_id: str) -> Generator[None, None, None]:
    """Give each xdist worker its own Redis database.

    All workers read `CACHE_LOCATION`, so they shared one database while each ran against
    its own test database. A list response cached by one worker could then be served to
    another one holding different data, and the autouse `cache.clear()` wiped the other
    workers' caches in the middle of their tests.
    """
    location = settings.CACHES["default"].get("LOCATION", "")
    if worker_id == "master" or not str(location).startswith("redis"):
        yield
        return

    # Redis has 16 databases; 0 and 1 are the app's own. The key prefix keeps workers
    # apart if there are ever more of them than databases left.
    index = 2 + int(worker_id.removeprefix("gw")) % 14
    caches = copy.deepcopy(settings.CACHES)
    caches["default"]["LOCATION"] = re.sub(r"/\d+$", f"/{index}", str(location))
    caches["default"]["KEY_PREFIX"] = worker_id
    with override_settings(CACHES=caches):
        yield


@pytest.fixture(autouse=True)
def clear_default_cache() -> None:
    from django.core.cache import cache

    cache.clear()


@pytest.fixture(autouse=True)
def never_answer_304(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stop the API answering `304 Not Modified` while the e2e suite runs.

    Chrome is shared by every test on a worker and `live_server` keeps one origin for the
    whole session, so a body cached in an earlier test is still in the browser when the next
    one starts. The API's ETags are built from version counters in Redis that the autouse
    `cache.clear()` resets to 1, so the same URL can produce the same ETag over a different
    database — the server then says 304 and Chrome shows the previous test's data.

    Always answering with the body keeps each test's data its own. Static files are
    unaffected: their ETags come from the file content, so the JS bundle stays cached.
    """
    monkeypatch.setattr("hope.api.caches._inm_matches", lambda *args, **kwargs: False)


@pytest.fixture(autouse=True)
def seed_currencies() -> None:
    Currency.objects.bulk_create(
        [
            Currency(code=code, vision_code=vision_code, name=name, is_crypto=is_crypto, active=active)
            for code, vision_code, name, is_crypto, active in CURRENCIES
        ],
        ignore_conflicts=True,
    )
    # ignore_conflicts keeps whatever row was there first, so check the result rather than the input.
    syp = set(Currency.objects.filter(code__in=["SYP", "SYP01"]).values_list("code", "vision_code", "active"))
    assert syp == {("SYP", "SYP", False), ("SYP", "SYP01", True)}, f"E2E seed lost the redenominated SYP layout: {syp}"


def _patch_sync_apps_for_no_migrations() -> None:
    """Patch Django's sync_apps to not skip apps without models_module.

    This is needed for --no-migrations to work correctly when models are
    defined in hope.models instead of hope.apps.*.models.

    Django's sync_apps() skips apps where models_module is None, but our
    models are in hope.models with app_label pointing to hope.apps.*.
    """
    from django.conf import settings
    from django.core.management.commands import migrate

    original_sync_apps = migrate.Command.sync_apps

    def patched_sync_apps(self, connection, app_labels):
        from django.apps import apps as django_apps

        import hope.models

        for app_config in django_apps.get_app_configs():
            if app_config.models_module is None and "hope" in app_config.name:
                app_config.models_module = hope.models

        # Execute premigrations.sql before syncing models that depend on
        # custom collations, extensions, and functions.
        filename = settings.TESTS_ROOT + "/../../development_tools/db/premigrations.sql"
        with open(filename, "r") as file:
            pre_sql = file.read()
        connection.cursor().execute(pre_sql)

        return original_sync_apps(self, connection, app_labels)

    migrate.Command.sync_apps = patched_sync_apps


def _retry_flush_on_deadlock() -> None:
    """Retry the teardown flush when Postgres picks it as a deadlock victim.

    A request the live server is still handling when a test ends can hold locks that the
    flush's TRUNCATE waits for. The request finishes within moments, so trying again works.
    """
    from django.core.management.base import CommandError
    from django.db import OperationalError
    from django.test import TransactionTestCase

    original_fixture_teardown = TransactionTestCase._fixture_teardown

    def fixture_teardown_with_retry(self):  # type: ignore
        for _ in range(3):
            try:
                return original_fixture_teardown(self)
            except CommandError as e:
                if not (isinstance(e.__cause__, OperationalError) and "deadlock detected" in str(e.__cause__)):
                    raise
                time.sleep(0.5)
        return original_fixture_teardown(self)

    TransactionTestCase._fixture_teardown = fixture_teardown_with_retry


def pytest_configure(config) -> None:  # type: ignore
    _patch_sync_apps_for_no_migrations()
    _retry_flush_on_deadlock()

    from django.conf import settings  # noqa

    settings.DATABASES["read_only"]["TEST"] = {"MIRROR": "default"}
    logging.disable(logging.CRITICAL)
    pytest.SELENIUM_PATH = os.path.dirname(__file__)


@pytest.fixture
def live_server_with_static(live_server, settings):
    """
    Wrap the live_server with StaticFilesHandler for Selenium tests.
    Also override storages for testing.
    """
    settings.STORAGES = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }

    # Wrap the existing live_server with static files handler
    live_server._static_handler = StaticFilesHandler(live_server._live_server_modified_settings)
    return live_server


@pytest.fixture
def business_area(create_unicef_partner: Any, create_role_with_all_permissions: Any) -> BusinessArea:
    business_area, _ = BusinessArea.objects.get_or_create(
        pk="c259b1a0-ae3a-494e-b343-f7c8eb060c68",
        code="0060",
        name="Afghanistan",
        long_name="THE ISLAMIC REPUBLIC OF AFGHANISTAN",
        region_code="64",
        region_name="SAR",
        slug="afghanistan",
        has_data_sharing_agreement=True,
        is_accountability_applicable=True,
        active=True,
        defaults={"timezone": "UTC"},
    )
    FlagState.objects.get_or_create(
        name="ALLOW_ACCOUNTABILITY_MODULE",
        condition="boolean",
        value="True",
        required=False,
    )
    return business_area


@pytest.fixture(autouse=True)
def create_super_user(business_area: BusinessArea) -> User:
    household_payee_type = PayeeTypeFactory(name="Household", gl_code="7700410", weight=30)

    BeneficiaryGroupFactory(
        id="913700c0-3b8b-429a-b68f-0cd3d2bcd09a",
        name="Main Menu",
        group_label="Items Group",
        group_label_plural="Items Groups",
        member_label="Item",
        member_label_plural="Items",
    )

    BeneficiaryGroupFactory(
        id="9cf21adb-74a9-4c3c-9057-6fb27feb4220",
        name="People",
        group_label="Household",
        group_label_plural="Households",
        member_label="Individual",
        member_label_plural="Individuals",
    )

    Partner.objects.get_or_create(name="TEST")
    partner, _ = Partner.objects.get_or_create(name="UNICEF")
    unicef_hq, _ = Partner.objects.get_or_create(name="UNICEF HQ", parent=partner)
    Partner.objects.get_or_create(name="UNHCR")

    permission_list = [role.value for role in Permissions]

    role, _ = Role.objects.update_or_create(name="Role", defaults={"permissions": permission_list})
    generate_small_areas_for_afghanistan_only()
    country, _ = Country.objects.get_or_create(
        iso_num="0004",
        defaults={"name": "Afghanistan", "short_name": "Afghanistan", "iso_code2": "AF", "iso_code3": "AFG"},
    )
    business_area.countries.add(country)

    if not (user := User.objects.filter(pk="4196c2c5-c2dd-48d2-887f-3a9d39e78916").first()):
        user = UserFactory(
            pk="4196c2c5-c2dd-48d2-887f-3a9d39e78916",
            is_superuser=True,
            is_staff=True,
            username="superuser",
            email="test@example.com",
            first_name="Test",
            last_name="Selenium",
            partner=unicef_hq,
        )
        user.set_password("testtest2")
        user.save()
    RoleAssignment.objects.get_or_create(
        user=user,
        role=Role.objects.get(name="Role"),
        business_area=business_area,
    )

    for partner in Partner.objects.exclude(name__in=["UNICEF", settings.DEFAULT_EMPTY_PARTNER]):
        partner.allowed_business_areas.add(business_area)
        role = RoleFactory(name=f"Role for {partner.name}")
        partner_role_assignmnet, _ = RoleAssignment.objects.get_or_create(
            business_area=business_area,
            partner=partner,
            role=role,
        )

    assert User.objects.filter(email="test@example.com").first()
    assert user.is_superuser

    dct_list = [
        {
            "label": "Full",
            "code": "full",
            "description": "Full individual collected",
            "active": True,
            "type": DataCollectingType.Type.STANDARD,
            "individual_filters_available": True,
            "household_filters_available": True,
        },
        {
            "label": "Size only",
            "code": "size_only",
            "description": "Size only collected",
            "active": True,
            "type": DataCollectingType.Type.STANDARD,
            "individual_filters_available": True,
            "household_filters_available": True,
        },
        {
            "label": "WASH",
            "code": "wash",
            "description": "WASH",
            "active": True,
            "type": DataCollectingType.Type.STANDARD,
            "individual_filters_available": True,
            "household_filters_available": True,
        },
        {
            "label": "Partial",
            "code": "partial",
            "description": "Partial individuals collected",
            "active": True,
            "type": DataCollectingType.Type.SOCIAL,
            "individual_filters_available": True,
            "household_filters_available": False,
        },
        {
            "label": "size/age/gender disaggregated",
            "code": "size_age_gender_disaggregated",
            "description": "No individual data",
            "active": True,
            "type": DataCollectingType.Type.STANDARD,
            "individual_filters_available": True,
            "household_filters_available": True,
        },
    ]

    for dct in dct_list:
        data_collecting_type, _ = DataCollectingType.objects.get_or_create(
            **{"payee_type": household_payee_type, **dct}
        )
        data_collecting_type.limit_to.add(business_area)
        data_collecting_type.save()
    household_payee_type.default_data_collecting_type = DataCollectingType.objects.filter(code="full").first()
    household_payee_type.save()
    partner_role_assignment, _ = RoleAssignment.objects.get_or_create(
        business_area=business_area, partner=partner, role=role
    )

    # add document types
    doc_type_keys = (
        "birth_certificate",
        "drivers_license",
        "electoral_card",
        "tax_id",
        "residence_permit_no",
        "bank_statement",
        "disability_certificate",
        "other_id",
        "foster_child",
    )
    for key in doc_type_keys:
        DocumentTypeFactory(key=key)
    DocumentType.objects.update_or_create(key="national_id", pk="227fcbc0-297a-4d85-8390-7de189278321")
    DocumentType.objects.update_or_create(key="national_passport", pk="012a3ecb-0d6e-440f-9c68-83e5bf1ccddf")
    return user


def _collect_migration_sql_statements() -> tuple[set[str], list]:
    from django.db.migrations.loader import MigrationLoader
    from django.db.migrations.operations.special import RunSQL

    orig = getattr(settings, "MIGRATION_MODULES", None)
    settings.MIGRATION_MODULES = {}

    loader = MigrationLoader(None, load=False)
    loader.load_disk()
    all_migrations = loader.disk_migrations
    if orig is not None:
        settings.MIGRATION_MODULES = orig

    apps = set()
    all_sqls = []
    for (app_label, _), migration in all_migrations.items():
        apps.add(app_label)
        for operation in migration.operations:
            if isinstance(operation, RunSQL):
                sql_statements = operation.sql if isinstance(operation.sql, (list, tuple)) else [operation.sql]
                all_sqls.extend(sql_statements)

    return apps, all_sqls


@pytest.fixture(scope="session", autouse=True)
def register_custom_sql_signal(django_db_setup: Any, django_db_blocker: Any) -> None:
    from django.db import connections
    from django.db.utils import ProgrammingError

    _apps, all_sqls = _collect_migration_sql_statements()

    with django_db_blocker.unblock():
        filename = settings.TESTS_ROOT + "/../../development_tools/db/premigrations.sql"
        with open(filename, "r") as file:
            pre_sql = file.read()
        conn = connections["default"]
        conn.cursor().execute(pre_sql)

        for stmt in all_sqls:
            try:
                conn.cursor().execute(stmt)
            except ProgrammingError as e:
                if "already exists" in str(e):
                    continue
                raise
