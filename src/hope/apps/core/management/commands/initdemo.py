"""Django Management Command: initdemo.

This command initializes demo data for the application by performing the following steps:

1. **Database Setup**:
    - Waits for the default database connection to be available.
    - Optionally drops existing databases unless the `--skip-drop` flag is used.
    - Migrates the databases to apply the latest schema.
    - Flushes specified databases to remove existing data.

2. **Fixture Loading**:
    - Loads a series of JSON fixtures into the databases to populate them with initial data.
    - Rebuilds the Elasticsearch search index to ensure it's in sync with the loaded data.

3. **Data Generation**:
    - Generates additional data such as delivery mechanisms, payment plans, and reconciled payment plans.
    - Updates Financial Service Providers (FSPs) with the latest information.

4. **User Creation**:
    - Creates users based on provided email lists, assigning appropriate roles and permissions.
    - Users can be added as staff, superusers, or testers based on input.

5. **Logging and Error Handling**:
    - Logs key actions and errors to assist with debugging and monitoring the initialization process.

**Usage Examples**:

- Initialize demo data with default settings:
  ```bash
  python manage.py initdemo
  ```

- Initialize demo data without dropping existing databases:
  ```bash
  python manage.py initdemo --skip-drop
  ```

- Initialize demo data and add specific staff and tester users:
  ```bash
  python manage.py initdemo --email-list="admin@example.com,user@example.com"
   --tester-list="tester1@example.com,tester2@example.com"
  ```

**Environment Variables**:

- `INITDEMO_EMAIL_LIST`: Comma-separated list of emails to be added as staff and superusers.
- `INITDEMO_TESTER_LIST`: Comma-separated list of emails to be added as testers.
- `INITDEMO_LARGE_PAYMENT_LIST`: When set (truthy), also generates a heavy payment plan with many payees.
"""

from argparse import ArgumentParser
import logging
import os
import time
from typing import Any

from constance import config
from django.conf import settings
from django.core.management import BaseCommand, call_command
from django.db import Error, OperationalError, connections
from django.utils import timezone
import elasticsearch
from flags.models import FlagState

from extras.test_utils.factories.account import create_superuser, generate_unicef_partners
from extras.test_utils.factories.geo import generate_area_types
from hope.apps.core.management.commands.demo_data.accountability import generate_feedback, generate_messages
from hope.apps.core.management.commands.demo_data.aurora import generate_aurora_test_data
from hope.apps.core.management.commands.demo_data.core import (
    generate_business_areas,
    generate_country_codes,
    generate_currencies,
    generate_data_collecting_types,
)
from hope.apps.core.management.commands.demo_data.engine import generate_rule_formulas
from hope.apps.core.management.commands.demo_data.flex_fields import generate_household_flex_fields
from hope.apps.core.management.commands.demo_data.grievance import generate_fake_grievances
from hope.apps.core.management.commands.demo_data.household import (
    generate_additional_doc_types,
    generate_beneficiary_groups,
    generate_implementing_partners,
    generate_people_program,
    generate_rdi,
)
from hope.apps.core.management.commands.demo_data.my_tasks import generate_my_tasks_demo
from hope.apps.core.management.commands.demo_data.payment import (
    generate_alternate_collector_payment_plan,
    generate_delivery_mechanisms,
    generate_payment_list,
    generate_payment_list_large,
    generate_reconciled_payment_list,
    generate_reconciliation_overdue_payment_plans,
    generate_vision_closure_payment_plan,
    update_fsps,
)
from hope.apps.core.management.commands.demo_data.pdu import generate_pdu_data
from hope.apps.geo.management.commands.init_geo_fixtures import generate_areas
from hope.models import BusinessArea, Partner, Role, RoleAssignment, User

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Initialize demo data for the application."

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument(
            "--skip-drop",
            action="store_true",
            default=False,
            help="Skip migrating - just reload the data",
        )
        parser.add_argument(
            "--email-list",
            type=str,
            help="Comma-separated list of emails to be added as staff and superusers",
        )
        parser.add_argument(
            "--tester-list",
            type=str,
            help="Comma-separated list of emails to be added as testers",
        )

    def _wait_for_database(self) -> None:
        db_connection = connections["default"]
        connected = False
        self.stdout.write("Waiting for database connection...")
        while not connected:
            try:
                db_connection.cursor()
                connected = True
            except OperationalError:
                connected = False
                time.sleep(0.5)

    def _setup_base_fixtures(self) -> User:
        self.stdout.write("Loading fixtures...")
        self.stdout.write("Seeding currencies...")
        generate_currencies()
        call_command("generateroles")
        generate_unicef_partners()
        call_command("loadcountries")
        generate_country_codes()
        generate_business_areas()
        self.stdout.write("Creating superuser...")
        user = create_superuser()
        call_command("generatedocumenttypes")
        role_with_all_perms = Role.objects.get(name="Role with all permissions")
        for ba_name in ["Global", "Afghanistan"]:
            RoleAssignment.objects.get_or_create(
                user=user,
                role=role_with_all_perms,
                business_area=BusinessArea.objects.get(name=ba_name),
            )
        return user

    def _generate_demo_data(self) -> None:
        self.stdout.write("Generating programs...")
        generate_people_program()
        self.stdout.write("Generating RDIs...")
        generate_rdi()
        self.stdout.write("Generating additional document types...")
        generate_additional_doc_types()
        self.stdout.write("Generating Engine core ...")
        generate_rule_formulas()
        try:
            self.stdout.write("Rebuilding search index...")
            call_command("search_index", "--rebuild", "-f")
        except elasticsearch.exceptions.RequestError as e:
            logger.warning(f"Elasticsearch RequestError: {e}")
        self.stdout.write("Generating delivery mechanisms...")
        generate_delivery_mechanisms()
        self.stdout.write("Generating payment list...")
        generate_payment_list()
        self.stdout.write("Generating real cash plans...")
        self.stdout.write("Generating reconciled payment list...")
        generate_reconciled_payment_list()
        self.stdout.write("Generating reconciliation overdue payment plans...")
        generate_reconciliation_overdue_payment_plans()
        self.stdout.write("Generating Vision closure payment plan...")
        generate_vision_closure_payment_plan()
        self.stdout.write("Generating alternate collector payment plan...")
        generate_alternate_collector_payment_plan()
        if os.getenv("INITDEMO_LARGE_PAYMENT_LIST"):
            self.stdout.write("Generating large payment list...")
            generate_payment_list_large()
        self.stdout.write("Updating FSPs...")
        update_fsps()
        self.stdout.write("Loading additional fixtures...")
        generate_pdu_data()
        self.stdout.write("Generating household flex fields...")
        generate_household_flex_fields()
        self.stdout.write("Generating messages...")
        generate_messages()
        generate_feedback()
        self.stdout.write("Generating aurora test data...")
        generate_aurora_test_data()
        self.stdout.write("Generating grievances...")
        generate_fake_grievances()
        self.stdout.write("Generating implementing partners...")
        generate_implementing_partners()

    def _create_users_from_email_lists(
        self, email_list: list[str], tester_list: list[str], role_with_all_perms: Role
    ) -> None:
        if not email_list and not tester_list:
            self.stdout.write("No email lists provided. Skipping user creation.")
            return

        afghanistan = BusinessArea.objects.get(slug="afghanistan")
        partner = Partner.objects.get(name="UNICEF")
        unicef_hq = Partner.objects.get(name=settings.UNICEF_HQ_PARTNER, parent=partner)
        combined_email_list: list[str] = [email.strip() for email in email_list + tester_list if email.strip()]

        if combined_email_list:
            self.stdout.write("Creating users...")
            for email in combined_email_list:
                try:
                    user = User.objects.create_user(email, email, "password", partner=unicef_hq)
                    RoleAssignment.objects.create(
                        user=user,
                        role=role_with_all_perms,
                        business_area=afghanistan,
                    )
                    if email in email_list:
                        user.is_staff = True
                        user.is_superuser = True
                    user.set_unusable_password()
                    user.save()
                    self.stdout.write(self.style.SUCCESS(f"Created user: {email}"))
                except Error as e:
                    logger.warning(f"Failed to create user {email}: {e}")

    def handle(self, *args: Any, **options: Any) -> None:
        start_time = timezone.now()

        self._wait_for_database()

        if not options["skip_drop"]:
            self.stdout.write("Dropping existing databases...")
            call_command("dropalldb")
            self.stdout.write("Migrating database...")
            call_command("migrate")

        self.stdout.write("Flushing databases...")
        call_command("flush", "--noinput")

        config.IS_ELASTICSEARCH_ENABLED = True

        self._setup_base_fixtures()
        role_with_all_perms = Role.objects.get(name="Role with all permissions")

        # Create role for WFP and UNHCR in Afghanistan
        role_planner = Role.objects.get(name="Planner")
        wfp_partner = Partner.objects.get(name="WFP")
        unhcr_partner = Partner.objects.get(name="UNHCR")
        afghanistan = BusinessArea.objects.get(slug="afghanistan")
        for partner in [wfp_partner, unhcr_partner]:
            partner.allowed_business_areas.add(afghanistan)
            RoleAssignment.objects.get_or_create(partner=partner, role=role_planner, business_area=afghanistan)

        # Geo app
        generate_area_types()
        generate_areas(country_names=["Afghanistan", "Croatia", "Ukraine"])
        # Core app
        generate_data_collecting_types()
        FlagState.objects.get_or_create(
            name="ALLOW_ACCOUNTABILITY_MODULE",
            condition="boolean",
            value="True",
            required=False,
        )
        generate_beneficiary_groups()

        self._generate_demo_data()

        email_list_env = os.getenv("INITDEMO_EMAIL_LIST")
        tester_list_env = os.getenv("INITDEMO_TESTER_LIST")
        email_list = (
            options["email_list"].split(",")
            if options.get("email_list")
            else email_list_env.split(",")
            if email_list_env
            else []
        )
        tester_list = (
            options["tester_list"].split(",")
            if options.get("tester_list")
            else tester_list_env.split(",")
            if tester_list_env
            else []
        )
        self._create_users_from_email_lists(email_list, tester_list, role_with_all_perms)

        self.stdout.write("Generating My Tasks demo...")
        generate_my_tasks_demo(
            User.objects.filter(
                role_assignments__role=role_with_all_perms, role_assignments__business_area=afghanistan
            ).distinct()
        )

        self.stdout.write(self.style.SUCCESS(f"Done in {timezone.now() - start_time}"))
