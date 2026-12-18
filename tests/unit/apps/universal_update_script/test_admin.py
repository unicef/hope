from datetime import timedelta
import json

from django.contrib import admin
from django.contrib.auth.models import Permission
from django.core.files.base import ContentFile
from django.urls import reverse
from django.utils import timezone
import pytest

from extras.test_utils.factories import BusinessAreaFactory, ProgramFactory, UserFactory
from hope.admin.universal_update_script import (
    ProgramAutocompleteSelect,
    ProgramChoiceField,
    UniversalUpdateAdmin,
    UniversalUpdateAdminForm,
    format_flex_field_label,
    format_program_label,
)
from hope.models import FlexibleAttribute, Program, UniversalUpdate, User

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin_user():
    return User.objects.create_superuser(
        username="root",
        email="root@root.com",
        password="password",
    )


@pytest.fixture
def client_logged(client, admin_user):
    client.login(username="root", password="password")
    return client


@pytest.fixture
def business_area():
    return BusinessAreaFactory(code="0060", slug="afghanistan", name="Afghanistan", active=True)


@pytest.fixture
def program(business_area):
    return ProgramFactory(
        name="Test Program for Household",
        status=Program.ACTIVE,
        business_area=business_area,
    )


@pytest.fixture
def removed_program(business_area):
    removed = ProgramFactory(
        name="Disability Cash Transfers",
        status=Program.DRAFT,
        business_area=business_area,
    )
    removed.delete()
    return removed


@pytest.fixture
def active_program(business_area, removed_program):
    return ProgramFactory(
        name="Disability Cash Transfers",
        status=Program.ACTIVE,
        business_area=business_area,
    )


def test_universal_update_admin_edit_page_loads(client_logged, program):
    universal_update = UniversalUpdate.objects.create(
        program=program,
        individual_fields=["given_name", "family_name"],
    )

    url = reverse(
        "admin:universal_update_script_universalupdate_change",
        args=(universal_update.pk,),
    )

    response = client_logged.get(url)

    assert response.status_code == 200
    assert format_program_label(program) in response.content.decode()


def test_add_page_program_field_uses_scoped_autocomplete(client_logged):
    autocomplete_url = reverse("admin:universal_update_script_universalupdate_program_autocomplete")

    response = client_logged.get(reverse("admin:universal_update_script_universalupdate_add"))

    assert response.status_code == 200
    assert autocomplete_url in response.content.decode()


def test_program_autocomplete_excludes_removed_and_shows_business_area(client_logged, active_program, removed_program):
    response = client_logged.get(
        reverse("admin:universal_update_script_universalupdate_program_autocomplete"),
        data={"term": "Disability Cash Transfers"},
    )

    assert response.status_code == 200
    results_by_id = {item["id"]: item["text"] for item in response.json()["results"]}
    assert str(active_program.pk) in results_by_id
    assert str(removed_program.pk) not in results_by_id
    assert active_program.business_area.name in results_by_id[str(active_program.pk)]


def test_program_autocomplete_without_term_lists_saveable_programmes(client_logged, active_program, removed_program):
    response = client_logged.get(
        reverse("admin:universal_update_script_universalupdate_program_autocomplete"),
    )

    assert response.status_code == 200
    result_ids = {item["id"] for item in response.json()["results"]}
    assert str(active_program.pk) in result_ids
    assert str(removed_program.pk) not in result_ids


def test_program_autocomplete_handles_invalid_page(client_logged, active_program):
    response = client_logged.get(
        reverse("admin:universal_update_script_universalupdate_program_autocomplete"),
        data={"page": "not-a-number"},
    )

    assert response.status_code == 200
    result_ids = {item["id"] for item in response.json()["results"]}
    assert str(active_program.pk) in result_ids


def test_program_autocomplete_view_runs_single_query(rf, django_assert_num_queries, active_program, removed_program):
    model_admin = UniversalUpdateAdmin(UniversalUpdate, admin.site)
    request = rf.get("/", data={"term": "Disability"})

    with django_assert_num_queries(1):
        response = model_admin.program_autocomplete_view(request)

    assert response.status_code == 200
    assert json.loads(response.content)["results"]


def test_program_autocomplete_matches_business_area_name(client_logged, active_program, removed_program):
    response = client_logged.get(
        reverse("admin:universal_update_script_universalupdate_program_autocomplete"),
        data={"term": active_program.business_area.name},
    )

    assert response.status_code == 200
    result_ids = {item["id"] for item in response.json()["results"]}
    assert str(active_program.pk) in result_ids


def test_formfield_for_foreignkey_leaves_non_program_relations_unchanged(rf):
    model_admin = UniversalUpdateAdmin(UniversalUpdate, admin.site)
    business_area_fk = Program._meta.get_field("business_area")

    formfield = model_admin.formfield_for_foreignkey(business_area_fk, rf.get("/"))

    assert not isinstance(formfield.widget, ProgramAutocompleteSelect)
    assert not isinstance(formfield, ProgramChoiceField)


@pytest.fixture
def staff_user_change_only():
    user = UserFactory(is_staff=True, is_superuser=False)
    perm = Permission.objects.get(
        content_type__app_label="universal_update_script",
        codename="change_universalupdate",
    )
    user.user_permissions.add(perm)
    return user


@pytest.fixture
def second_business_area():
    return BusinessAreaFactory(code="0070", slug="kenya", name="Kenya", active=True)


@pytest.fixture
def second_program(second_business_area):
    return ProgramFactory(
        name="Kenya Emergency Cash",
        status=Program.ACTIVE,
        business_area=second_business_area,
    )


def test_changelist_orders_newest_first_and_filters_by_country(
    client,
    staff_user_change_only,
    program,
    second_program,
):
    client.force_login(staff_user_change_only)
    older = UniversalUpdate.objects.create(program=program)
    newer = UniversalUpdate.objects.create(program=second_program)
    now = timezone.now()
    UniversalUpdate.objects.filter(pk=older.pk).update(created_at=now - timedelta(days=2))
    UniversalUpdate.objects.filter(pk=newer.pk).update(created_at=now)

    changelist_url = reverse("admin:universal_update_script_universalupdate_changelist")
    response = client.get(changelist_url)
    assert response.status_code == 200
    object_ids = list(response.context["cl"].result_list.values_list("pk", flat=True))
    assert object_ids == [newer.pk, older.pk]

    filtered_response = client.get(
        changelist_url,
        data={"program__business_area__exact": str(program.business_area_id)},
    )
    assert filtered_response.status_code == 200
    filtered_ids = list(filtered_response.context["cl"].result_list.values_list("pk", flat=True))
    assert filtered_ids == [older.pk]


def test_flex_field_choices_show_english_label_and_fallback_to_name():
    FlexibleAttribute.objects.create(
        name="muac_score",
        type=FlexibleAttribute.INTEGER,
        associated_with=FlexibleAttribute.ASSOCIATED_WITH_INDIVIDUAL,
        label={"English(EN)": "MUAC Score"},
    )
    FlexibleAttribute.objects.create(
        name="raw_hh_key",
        type=FlexibleAttribute.STRING,
        associated_with=FlexibleAttribute.ASSOCIATED_WITH_HOUSEHOLD,
        label={"English(EN)": ""},
    )
    FlexibleAttribute.objects.create(
        name="photo",
        type=FlexibleAttribute.IMAGE,
        associated_with=FlexibleAttribute.ASSOCIATED_WITH_INDIVIDUAL,
        label={"English(EN)": "Photo"},
    )
    FlexibleAttribute.objects.create(
        name="pdu_field",
        type=FlexibleAttribute.PDU,
        associated_with=FlexibleAttribute.ASSOCIATED_WITH_HOUSEHOLD,
        label={"English(EN)": "PDU Field"},
    )

    form = UniversalUpdateAdminForm()
    ind_choices = dict(form.fields["individual_flex_fields_fields"].widget.choices)
    hh_choices = dict(form.fields["household_flex_fields_fields"].widget.choices)
    household_choices = dict(form.fields["household_fields"].widget.choices)

    assert ind_choices["muac_score"] == "MUAC Score (muac_score)"
    assert hh_choices["raw_hh_key"] == "raw_hh_key"
    assert "photo" not in ind_choices
    assert "pdu_field" not in hh_choices
    assert household_choices["child_hoh"] == "hh__child_hoh"
    assert household_choices["address"] == "address"
    assert format_flex_field_label("x", None) == "x"


def test_admin_buttons_enforce_custom_permissions_for_staff_user(
    client,
    staff_user_change_only,
    program,
):
    universal_update = UniversalUpdate.objects.create(program=program)
    universal_update.update_file.save("upload.xlsx", ContentFile(b"dummy"))

    client.force_login(staff_user_change_only)
    change_url = reverse("admin:universal_update_script_universalupdate_change", args=(universal_update.pk,))
    gen_url = reverse(
        "admin:universal_update_script_universalupdate_generate_xlsx_template", args=(universal_update.pk,)
    )
    start_url = reverse(
        "admin:universal_update_script_universalupdate_start_universal_update_task", args=(universal_update.pk,)
    )

    # Without custom permissions: buttons hidden and endpoints forbidden
    response_no_perm = client.get(change_url)
    assert response_no_perm.status_code == 200
    html_no_perm = response_no_perm.content.decode()
    assert "Generate Excel Template" not in html_no_perm
    assert "Start Universal Update Task" not in html_no_perm
    assert client.get(gen_url).status_code == 403
    assert client.get(start_url).status_code == 403

    # Grant custom permissions: both buttons become visible
    perms = Permission.objects.filter(
        content_type__app_label="universal_update_script",
        codename__in=["can_generate_universal_update_template", "can_run_universal_update"],
    )
    staff_user_change_only.user_permissions.add(*perms)
    # Re-fetch fresh user permission cache
    client.force_login(User.objects.get(pk=staff_user_change_only.pk))

    response_with_perm = client.get(change_url)
    assert response_with_perm.status_code == 200
    html_with_perm = response_with_perm.content.decode()
    assert "Generate Excel Template" in html_with_perm
    assert "Start Universal Update Task" in html_with_perm
