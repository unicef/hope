# Plan: move old Selenium suite into `tests/e2e/new_selenium`

## Context
`tests/e2e` holds two Selenium suites:
- **old**: raw Selenium with `Common → BaseComponents → PageObject` (`tests/e2e/page_object/**`, `tests/e2e/helpers/helper.py`), class-based tests, autouse `driver/browser/login` fixtures in `tests/e2e/conftest.py`.
- **new**: SeleniumBase `HopeTestBrowser` (`tests/extras/test_utils/selenium.py`) + `browser`/`login`/`grant_permission`/`user_with_no_permissions` in `tests/e2e/new_selenium/conftest.py`, rules in `tests/e2e/SELENIUM_E2E_PATTERNS.md`.

Goal: re-cover every scenario from the old `tests/e2e` suite as a new-style Selenium test in `tests/e2e/new_selenium/`, delete each old test once its scenario is covered, and finally delete the old infrastructure.

## Rules for every migration PR (one module = one PR)
1. Write new tests in `tests/e2e/new_selenium/<module>/` following `SELENIUM_E2E_PATTERNS.md`: plain `def test_*`, no classes, no `sleep`, no autouse data fixtures, no `if/for` in test bodies, factories from `extras.test_utils.factories` (not `old_factories`), `data-cy` CSS selectors, `pytest.mark.parametrize` instead of loops, `grant_permission` for permission scenarios.
2. Domain data fixtures go in the module `conftest.py`; reuse existing ones (`new_selenium/payment_module/conftest.py`, `targeting/conftest.py`, `grievance/conftest.py`, `program_details/conftest.py`, `programme_population/conftest.py`, `people/conftest.py`) before writing new ones.
3. Each old test gets one of two outcomes:
   - **NEW** – port the scenario as a new-style Selenium test (file named in the checklist). Several old tests may merge into one parametrized test when they are the same flow with different data.
   - **COVERED** – an existing `new_selenium` test already exercises the same scenario (name it in the PR description). Before deleting the old test, compare it step by step with the new one and add any missing assertions to the new test.
   For both, compare every old assertion and step with the new test, and keep label texts, column headers and their order, pagination (`Rows per page` and the row count), empty-table texts and navigation through the side menu and tabs. Name anything left out, and why, in the PR description.
4. Delete the old test file **and** any page object / old conftest fixture that becomes unused in the same PR. Some old test files import helpers from each other (`grep -rn 'from e2e\.[a-z_]*\.test_' tests/e2e`); move such a helper into the importing file before deleting its source, and check `pytest --collect-only tests/e2e`.
5. Update the counter below in the same PR.
6. Verify: `tox -e tests -- pytest --no-migrations --create-db --headless tests/e2e/new_selenium/<module>/` (plus one `-n auto` run to check xdist isolation), `tox -e lint`, `tox -e mypy`. Always pass `--headless`: SeleniumBase opens visible Chrome windows without it (CI passes it too). The old suite is headless already.

## Progress counter
Units = old `def test_*` functions (parametrize cases count once; `test_program` is a fixture). Recount the remaining ones with:
```bash
grep -rhE '^\s*def test_' tests/e2e --include='test_*.py' --exclude-dir=new_selenium | grep -vc 'def test_program('
```

| # | Module (old path) | Old tests | Migrated | Status |
|---|---|---:|---:|---|
| 1 | `login_via_admin_panel` | 7 | 7 | ✅ |
| 2 | `error_page` + `access_denied` | 3 | 3 | ✅ |
| 3 | `program_log` | 2 | 2 | ✅ |
| 4 | `programme_user` | 1 | 1 | ✅ |
| 5 | `country_search` | 3 | 3 | ✅ |
| 6 | `country_dashboard` | 1 | 1 | ✅ |
| 7 | `managerial_console` | 2 | 2 | ✅ |
| 8 | `drawer` | 4 | 4 | ✅ |
| 9 | `accountability` | 4 | 4 | ✅ |
| 10 | `programme_population` (hh/ind/PDU) | 12 | 12 | ✅ |
| 11 | `people` | 7 | 7 | ✅ |
| 12 | `programme_management` | 8 | 8 | ✅ |
| 13 | `generic_import` | 15 | 15 | ✅ |
| 14 | `filters` | 4 | 4 | ✅ |
| 15 | `payment_verification` | 10 | 10 | ✅ |
| 16 | `payment_module` | 9 | 9 | ✅ |
| 17 | `targeting` | 21 | 21 | ✅ |
| 18 | `grievance/feedback` | 12 | 12 | ✅ |
| 19 | `grievance/grievance_dashboard` | 2 | 2 | ✅ |
| 20 | `grievance/grievance_tickets` | 25 | 25 | ✅ |
| 21 | Old infra cleanup | – | – | 🟡 in review |
| | **Total** | **152** | **152** | **100 %** |

`[████████████████████] 152 / 152`. Update it after each PR: 1 block per ~8 tests. An "in review" module counts as migrated only on its own branch; drop the mark when its PR merges.

The new suite already has 46 test files and ~250 test functions. These do not count toward the 152.

Order: small, isolated modules first (1–9) to settle shared fixtures, then population/programme (10–14), then payments/targeting/grievance (15–20), which overlap most with tests already in the new suite.

---

## Per-module action points

Legend: `NEW <new_selenium/...>` · `COVERED <existing new test>` (verify assertions, then delete).

### 1. `login_via_admin_panel/test_login.py` (7) → `new_selenium/auth/test_admin_login.py`
- [x] test_login_superuser → NEW `test_admin_login[superuser]`
- [x] test_login_normal_user → NEW `test_admin_login[staff-without-permissions]`
- [x] test_login_with_valid_username_and_invalid_password → NEW `test_admin_login_with_invalid_credentials_shows_error[invalid-password]`
- [x] test_login_with_invalid_username_and_valid_password → NEW `…[invalid-username]`
- [x] test_login_with_invalid_username_and_invalid_password → NEW `…[invalid-username-and-password]`
- [x] test_not_logged_main_page → NEW `test_anonymous_user_sees_login_page`
- [x] test_log_out_via_admin_panel → NEW `test_log_out_via_admin_panel`
- [x] Delete `page_object/admin_panel/` and the `page_admin_panel` fixture (done in module 20, part 1, together with `test_grievance_tickets_go_to_admin_panel_button`)

### 2. `error_page/` (2) + `access_denied/` (1) → `new_selenium/error_page/test_error_pages.py`
- [x] test_page_not_found_for_missing_program → NEW `test_page_not_found[missing-program]`
- [x] test_page_not_found_for_unknown_route → NEW `test_page_not_found[unknown-route]`
- [x] test_access_denied_for_user_without_business_area → NEW `test_access_denied_for_user_without_business_area`
- [x] Delete `page_object/error_page/` and the `page_error` / `page_access_denied` fixtures

### 3. `program_log/test_program_log.py` (2) → `new_selenium/activity_log/test_activity_log.py`
- [x] test_smoke_program_log → NEW `test_activity_log_lists_entry[programme-log]` (entry created by `LogEntryFactory`) + `test_finishing_programme_is_logged[programme-log]` (entry created by finishing the programme in the UI)
- [x] test_smoke_activity_log → NEW `test_activity_log_lists_entry[activity-log]` + `test_finishing_programme_is_logged[activity-log]`
- [x] Delete `page_object/program_log/` and the `page_program_log` fixture

### 4. `programme_user/test_programme_user.py` (1) → `new_selenium/program_details/test_programme_users.py`
- [x] test_smoke_programme_users → NEW `test_programme_users_lists_user_with_roles`
- [x] Delete `page_object/programme_users/` and the `page_programme_users` fixture

### 5. `country_search/test_country_search.py` (3) → `new_selenium/country_search/test_country_search.py`
- [x] test_country_search_finds_household_by_id → NEW `test_country_search_finds_beneficiary_by_id[household]`
- [x] test_country_search_finds_individual_by_id → NEW `test_country_search_finds_beneficiary_by_id[individual]`
- [x] test_country_search_shows_no_results_for_unknown_id → NEW `test_country_search_shows_no_results_for_unknown_id`
- [x] Delete `page_object/country_search/` and the `page_country_search` fixture

### 6. `country_dashboard/test_country_dashboard.py` (1) → `new_selenium/dashboard/test_country_dashboard.py`
- [x] test_smoke_country_dashboard → NEW `test_country_dashboard_shows_metrics_from_payments` (exact metric values from factory payments)
- [x] Delete `page_object/country_dashboard/`, the `page_country_dashboard` fixture and the unused `get_nav_country_dashboard` helpers

### 7. `managerial_console/test_managerial_console.py` (2) → `new_selenium/managerial_console/test_managerial_console.py`
- [x] test_managerial_console_renders_all_sections → NEW `test_managerial_console_renders_all_sections`
- [x] test_managerial_console_happy_path → NEW `test_managerial_console_approve_authorize_and_release_payment_plan` (also asserts the programme filter, the final status and the approval records)
- [x] Delete `page_object/managerial_console/`, the `page_managerial_console` fixture and the `get_nav_managerial_console` helper

### 8. `drawer/test_drawer.py` (4) → `new_selenium/navigation/test_drawer.py`
- [x] test_social_worker_program_drawer_order → NEW `test_programme_drawer_order[social-worker]`
- [x] test_normal_program_drawer_order → NEW `test_programme_drawer_order[normal]`
- [x] test_all_program_drawer_order → NEW `test_all_programmes_drawer_order` (no programme to parametrize over, so a separate test)
- [x] test_inactive_draft_subheader → NEW `test_inactive_programme_shows_inactive_subheader[draft_program|finished_program]` + `test_active_programme_has_no_inactive_subheader` (programmes opened by URL; switching through the global filter is covered by `test_global_program_filter_*`)

### 9. `accountability/` (4) → `new_selenium/accountability/`
- [x] test_smoke_accountability_communication → NEW `test_communication.py::test_communication_list_shows_message`
- [x] test_smoke_accountability_communication_details → NEW `test_communication.py::test_communication_details_shows_message`
- [x] test_smoke_accountability_surveys → NEW `test_surveys.py::test_surveys_list_shows_survey`
- [x] test_smoke_accountability_surveys_details → NEW `test_surveys.py::test_survey_details_shows_survey_and_recipient`
- [x] Delete `page_object/accountability/`, the four `page_accountability_*` fixtures and the unused `get_nav_accountability` / `_communication` / `_surveys` helpers

### 10. `programme_population/` (12) → `new_selenium/programme_population/`
- [x] test_smoke_page_households → NEW `test_households.py::test_households_list_shows_household`
- [x] test_smoke_page_households_details → NEW `test_households.py::test_household_details_shows_household`
- [x] test_smoke_page_individuals → NEW `test_individuals.py::test_individuals_list_shows_individual`
- [x] test_smoke_page_individuals_details → NEW `test_individuals.py::test_individual_details_shows_individual` (birth date relative to today instead of `freeze_time`)
- [x] test_periodic_data_template_export_and_download → NEW `test_periodic_data_templates.py::test_export_and_download_template`
- [x] test_periodic_data_template_list → NEW `test_periodic_data_templates.py::test_template_list_shows_template`
- [x] test_periodic_data_template_details → NEW `test_periodic_data_templates.py::test_template_details_shows_rounds`
- [x] test_periodic_data_template_create_and_download → NEW `test_periodic_data_templates.py::test_create_and_download_template`
- [x] test_periodic_data_update_upload_success → NEW `test_periodic_data_xlsx_upload.py::test_upload_xlsx_updates_individual`
- [x] test_periodic_data_update_upload_form_error → NEW `test_periodic_data_xlsx_upload.py::test_upload_xlsx_with_invalid_value_shows_form_errors` (not parametrized with the upload error: the two flows assert different elements after different steps)
- [x] test_periodic_data_update_upload_error → NEW `test_periodic_data_xlsx_upload.py::test_upload_xlsx_for_unknown_template_shows_error`
- [x] test_periodic_data_uploads_list → NEW `test_periodic_data_xlsx_upload.py::test_uploads_list_shows_upload`
- [x] Delete `page_object/programme_population/individuals_details.py`, `PDUXlsxTemplatesDetails` and the `page_individuals_details` / `page_pdu_xlsx_templates_details` fixtures. The rest of `page_object/programme_population/` is still used by `grievance_tickets/test_e2e_grievance_tickets.py`; delete it in module 20.
- [x] `prepare_xlsx_file` moved to `new_selenium/programme_population/conftest.py`

### 11. `people/` (7) → `new_selenium/people/`
- [x] test_smoke_page_people → NEW `test_people.py::test_people_list_is_empty_without_people`
- [x] test_smoke_page_details_people → NEW `test_people.py::test_person_details_shows_person`
- [x] test_people_happy_path → NEW `test_people.py::test_person_details_shows_payment`
- [x] test_check_people_data_after_grievance_ticket_processed → NEW `test_people.py::test_person_data_updated_after_grievance_ticket_processed` (now also asserts the updated data)
- [x] test_people_periodic_data_update_upload_success → NEW `test_people_periodic_data_update.py::test_upload_xlsx_updates_person`
- [x] test_people_periodic_data_update_upload_form_error → NEW `test_people_periodic_data_update.py::test_upload_xlsx_with_invalid_value_shows_form_errors`
- [x] test_people_periodic_data_uploads_list → NEW `test_people_periodic_data_update.py::test_uploads_list_shows_upload`
- [x] Delete `page_object/people/`, the PDU page objects in `page_object/programme_population/` and their fixtures (`individuals.py` is still used by module 20). `upload_xlsx` and `update_cell` moved to `new_selenium/programme_population/conftest.py`, shared by both modules.

### 12. `programme_management/test_programme_management.py` (8) → `new_selenium/program_details/`
- [x] test_create_programme_check → COVERED `test_create_programme_all_fields` (extended with the programmes list search) + `test_create_programme_mandatory_fields_only` (Regular payments, no administrative areas)
- [x] test_create_programme_delete_partners → NEW `test_programme_partners.py::test_delete_partner_while_creating_programme` (checks the saved access: the details page lists every partner with a business area wide role, and only those can be selected)
- [x] test_create_programme_add_partners_business_area → NEW `test_programme_partners.py::test_partner_with_admin_area_access`
- [x] test_create_programme_back_scenarios → NEW `test_create_program.py::test_create_programme_keeps_values_when_going_back`
- [x] test_create_programme_chose_dates_via_calendar → NEW `test_create_program.py::test_create_programme_dates_chosen_in_calendar`
- [x] test_create_programme_accesses → NEW `test_programme_partners.py::test_partner_access_is_saved`
- [x] test_programme_partners → NEW `test_programme_partners.py::test_only_partners_with_role_in_business_area_can_be_selected` + `test_edit_partner_access`
- [x] test_edit_programme_with_rdi → NEW `test_edit_program.py::test_edit_programme_with_rdi_locks_time_series_fields` (also checks the new name and the third round are saved)
- [x] Delete `page_object/programme_management/` and the `page_programme_management` fixture
- [x] `page_object/programme_details/` was still used by `filters` and `grievance/feedback`; deleted in module 18.

### 13. `generic_import/test_generic_import.py` (15) → `new_selenium/generic_import/test_generic_import_form.py`
Already in new suite: `test_generic_import_data.py`.
- [x] test_xlsx_file_path → fixture, not a test; the file is uploaded by the tests below
- [x] test_happy_path_full_import → COVERED `test_generic_import_creates_rdi_with_household_individual_document_and_account` (extended with the title and the alert text)
- [x] test_business_area_is_required_field → NEW `test_business_area_is_required`
- [x] test_program_select_disabled_until_ba_selected → NEW `test_program_select_disabled_until_business_area_selected`
- [x] test_file_upload_field_exists → NEW `test_file_upload_field`
- [x] test_validation_invalid_file_extension → NEW `test_invalid_file_extension_is_rejected`
- [x] test_dynamic_program_loading → NEW `test_programs_load_after_selecting_business_area`
- [x] test_business_area_change_resets_program → NEW `test_business_area_change_resets_program`
- [x] test_drag_and_drop_file_upload → NEW `test_drag_and_drop_file_upload` (dispatches a real drop event)
- [x] test_autoselect_single_business_area → NEW `test_single_option_is_preselected[business-area]`
- [x] test_autoselect_single_program → NEW `test_single_option_is_preselected[program]`
- [x] test_no_permission_access_denied → NEW `test_user_without_generic_import_permission_is_denied`
- [x] test_import_with_validation_errors → NEW `test_import_with_missing_columns_fails_import`
- [x] test_file_size_display → NEW `test_file_size_is_displayed`
- [x] test_submit_button_state_during_upload → NEW `test_submit_button_state_during_upload` (holds the request to check the uploading state)
- [x] Delete `page_object/generic_import/` and the `page_generic_import` fixture

### 14. `filters/test_filters.py` (4) → `new_selenium/filters/test_list_filters.py`
- [x] test_filters_selected_program → NEW `test_list_page_shows_filters[<page>]` (one case per list page; Programme Users had no filters to check)
- [x] test_filters_happy_path_search_filter → NEW `test_search_filter[<page>]` (asserts which rows are shown/hidden instead of row counts)
- [x] test_grievance_tickets_filters_of_households_and_individuals → COVERED `test_search_filter[grievance-tickets]` (same flow, also checks the page title)
- [x] test_payment_verification_list_filters → COVERED `test_search_filter[payment-verification]` (same flow)
- [x] Delete `page_object/filters.py` and the `filters` fixture (`create_grievance` moved into `grievance_tickets/test_e2e_grievance_tickets.py`, its only other user)

### 15. `payment_verification/test_payment_verification.py` (10) → `new_selenium/payment_verification/`
Already in new suite: `test_activate_verification_plan.py`.
- [x] test_smoke_payment_verification → NEW `test_verification_list.py::test_verification_list_shows_payment_plan` (also checks the column order)
- [x] test_smoke_payment_verification_details → NEW `test_verification_list.py::test_verification_details_shows_payment_plan_and_verification_plan` (with the dates, sampling and counters from the happy path)
- [x] test_happy_path_payment_verification → split into NEW `test_activate_verification_plan.py::test_delete_and_create_verification_plan`, `test_manual_verification.py::test_payment_details_shows_payment_and_verification` and `test_manual_verification_sets_payment_status[received-other-amount]`
- [x] test_payment_verification_successful_not_received → NEW `test_manual_verification.py::test_manual_verification_sets_payment_status[not-received]` (plus a new `[received-full-amount]` case)
- [x] test_payment_verification_partially_successful_received_and_grievance_ticket → NEW `test_manual_verification.py::test_grievance_ticket_for_partially_received_payment_updates_verification`
- [x] test_payment_verification_xlsx_successful → NEW `test_xlsx_verification.py::test_xlsx_import_sets_payment_status[received]` (edits the exported file by header name, not column number)
- [x] test_payment_verification_xlsx_partially_successful → NEW `…[received-with-issues]`
- [x] test_payment_verification_xlsx_not_received → NEW `…[not-received]`
- [x] test_payment_verification_discard → NEW `test_activate_verification_plan.py::test_discard_active_verification_plan_returns_it_to_pending` + `test_xlsx_verification.py::test_downloaded_xlsx_plan_can_be_marked_as_invalid_but_not_discarded` (the UI hides Discard once the file is downloaded, so the old "You cant discard…" alert can't be reached anymore; the test checks the button is gone instead)
- [x] test_payment_verification_xlsx_invalid → NEW `test_xlsx_verification.py::test_downloaded_xlsx_plan_can_be_marked_as_invalid_but_not_discarded`
- [x] Delete `page_object/payment_verification/` and the `page_payment_verification` / `page_payment_verification_details` / `page_payment_record` fixtures

### 16. `payment_module/test_e2e_payment_plans.py` (9) → `new_selenium/payment_module/`
Already in new suite: lifecycle, entitlement, top-up, group, details, close, follow-up, cycles.
- [x] test_smoke_payment_plan → NEW `test_payment_plan_list.py::test_payment_plan_list_shows_payment_plan`
- [x] test_smoke_new_payment_plan → NEW `test_create_payment_plan.py::test_new_payment_plan_form_shows_fields`
- [x] test_smoke_details_payment_plan → NEW `test_payment_plan_list.py::test_payment_plan_details_shows_summary` (`test_payment_details.py` covers the payment page, not the plan page)
- [x] test_payment_plan_happy_path → NEW `test_create_payment_plan.py::test_create_payment_plan_and_take_it_to_accepted`
- [x] test_payment_plan_exclude_not_lock_error → NEW `test_payment_plan_exclusions.py::test_exclusions_cannot_be_created_for_accepted_payment_plan` (asserts the disabled button and its tooltip instead of a click error)
- [x] test_payment_plan_save_exclude_people → NEW `test_payment_plan_exclusions.py::test_save_exclusion_updates_payment_plan_summary[people]`
- [x] test_payment_plan_save_exclude → NEW `…[households]`
- [x] test_payment_plan_creation_error → NEW `test_create_payment_plan.py::test_saving_empty_payment_plan_form_shows_required_errors`
- [x] test_payment_plan_supporting_documents → NEW `test_supporting_documents.py::test_upload_supporting_document`
- [x] Delete `page_object/payment_module/` and its 5 fixtures in `tests/e2e/conftest.py`

### 17. `targeting/test_targeting.py` (21) → `new_selenium/targeting/`
Already in new suite: target population, criteria, list, permissions, status flow, vulnerability score, social-worker exclusions.
- [x] test_smoke_targeting_page → COVERED `test_target_population.py::test_tp_list_shows_group_header_row` (extended with the page title, the CREATE NEW button, the column labels in order and the row count)
- [x] test_smoke_targeting_create_use_filters → COVERED `test_tp_criteria.py::test_household_size_rule_targets_only_matching_households` (extended with the page title, the SAVE button and the household / individual rule buttons)
- [x] test_smoke_targeting_create_use_ids → COVERED `test_tp_by_ids.py::test_create_tp_by_ids` (asserts both ID inputs)
- [x] test_smoke_targeting_details_page → NEW `test_target_population.py::test_tp_details_shows_summary` (counts come from factory households of known sex and age)
- [x] test_create_targeting_for_people → NEW `test_tp_criteria.py::test_disability_rule_targets_matching_people`
- [x] test_create_targeting_for_normal_program → NEW `test_tp_criteria.py::test_residence_status_rule_targets_refugee_households` (single-choice rule, not covered by the household-size test)
- [x] test_create_targeting_with_pdu_string_criteria → NEW `test_tp_pdu_criteria.py::test_pdu_rule_targets_matching_household[string]`
- [x] test_create_targeting_with_pdu_bool_criteria → NEW `…[bool]` + `test_edit_pdu_rule_retargets[bool]`
- [x] test_create_targeting_with_pdu_decimal_criteria → NEW `…[decimal]` + `test_edit_pdu_rule_retargets[decimal]`
- [x] test_create_targeting_with_pdu_date_criteria → NEW `…[date]`
- [x] test_create_targeting_with_pdu_null_criteria → NEW `…[null]`
- [x] test_create_targeting_for_people_with_pdu → NEW `test_tp_pdu_criteria.py::test_people_pdu_rule_targets_matching_person`
- [x] test_targeting_create_use_ids_hh → NEW `test_tp_by_ids.py::test_create_tp_by_ids[household]`
- [x] test_targeting_create_use_ids_individual → NEW `…[individual]`
- [x] test_copy_targeting → COVERED `test_target_population.py::test_duplicate_tp_with_group_and_purpose` (now duplicates a built target population and checks the status, programme and counts of the copy)
- [x] test_edit_targeting → NEW `test_target_population.py::test_edit_tp_criteria_and_name` (the added rule narrows the targeted households; the old one only checked the text)
- [x] test_exclude_households_with_sanction_screen_flag → NEW `test_tp_criteria.py::test_exclude_sanction_list_flag_is_saved[programme-population|people]`
- [x] test_targeting_info_button → NEW `test_target_population.py::test_targeting_info_dialog_shows_tabs`
- [x] test_targeting_and_labels → NEW `test_tp_list.py::test_tp_list_sorting[<column>]` (ascending and descending for each of the 6 columns)
- [x] test_targeting_parametrized_rules_filters → COVERED by `test_exclude_active_adjudication_ticket_flag_drops_household` (adjudication flag) and `test_criteria_combines_and_or_rules` ("Females Age 0 - 5" range). The old "0 - 11" came from typing "1" twice and is not kept
- [x] test_targeting_parametrized_rules_filters_and_or → NEW `test_tp_criteria.py::test_criteria_combines_and_or_rules` (the existing OR test only has two household-size criteria)
- [x] Delete `page_object/targeting/` and the `page_targeting` / `page_targeting_create` / `page_targeting_details` fixtures

### 18. `grievance/feedback/test_feedback.py` (12) → `new_selenium/grievance/test_feedback.py`
- [x] test_check_feedback_page → NEW `test_feedback_list_shows_feedbacks` (also checks the rows of two factory feedbacks)
- [x] test_check_feedback_details_page → NEW `test_feedback_details_shows_feedback` (asserts every detail of a factory feedback)
- [x] test_create_feedback_mandatory_fields → NEW `test_create_feedback_without_beneficiary[positive|negative]`
- [x] test_create_feedback_optional_fields → NEW (same params: it was the same flow as the mandatory-fields test)
- [x] test_check_feedback_filtering_by_chosen_programme → NEW `test_programme_feedback_list_shows_only_programme_feedback` + `test_feedback_list_of_programme_without_feedback_is_empty` (the feedback gets its programme from the factory; setting it in the UI is covered by `test_edit_feedback`)
- [x] test_create_feedback_with_household → NEW `test_create_feedback_linked_to_beneficiary[household]`
- [x] test_create_feedback_with_household_and_individual → NEW `…[household-and-member]`
- [x] test_create_feedback_with_individual → NEW `…[member]` (picks only the member; the old test picked a household first, the same as the case above)
- [x] test_edit_feedback → NEW `test_edit_feedback` (sets an active programme instead of a draft one)
- [x] test_create_linked_ticket → NEW `test_create_linked_ticket_from_feedback`
- [x] test_feedback_errors → NEW `test_create_feedback_shows_required_errors` (also checks the issue type error)
- [x] test_feedback_identity_verification → NEW `test_identity_verification_shows_household_and_member_data`
- [x] Delete `page_object/grievance/feedback.py`, `new_feedback.py`, `details_feedback_page.py`, `page_object/programme_details/` and the `page_feedback` / `page_feedback_details` / `page_new_feedback` / `page_programme_details` fixtures

### 19. `grievance/grievance_dashboard/test_grievance_dashboard.py` (2) → `new_selenium/grievance/test_grievance_dashboard.py`
- [x] test_smoke_grievance_dashboard → NEW `test_grievance_dashboard_shows_ticket_counts_and_resolution` (7 factory tickets instead of 100, with the same user/system and open/closed split and a non-integer average; dates set with `update()` instead of switching off `auto_now`)
- [x] test_grievance_dashboard_happy_path → NEW `test_closing_ticket_updates_dashboard` (opens the ticket by its ID instead of the first row, and checks the ticket is closed in the DB)
- [x] Delete `page_object/grievance/grievance_dashboard.py` and the `page_grievance_dashboard` fixture

### 20. `grievance/grievance_tickets/test_e2e_grievance_tickets.py` (25) → `new_selenium/grievance/`
Already in new suite: `test_grievance_tickets.py` (referral), `test_my_tasks.py`, `test_needs_adjudication_management.py`, `test_household_data_update_admin_area.py`, `test_latin_names_data_change.py`. Split into 3 PRs: (1) list/details, (2) create (incl. the three tests that go through the new-ticket wizard: linked ticket, documentation, identity verification), (3) process.
- [x] test_check_grievance_tickets_user_generated_page → NEW `test_ticket_list.py::test_ticket_list_shows_tickets_and_bulk_actions[user-generated]`
- [x] test_check_grievance_tickets_system_generated_page → NEW `…[system-generated]` (also checks the column headers)
- [x] test_check_grievance_tickets_details_page → NEW `test_ticket_details.py::test_referral_details[all-programmes]`
- [x] test_check_grievance_tickets_details_page_normal_program → NEW `…[programme]`
- [x] test_check_grievance_tickets_details_page_social_worker_program → NEW `test_ticket_details.py::test_ticket_details_in_social_worker_programme`
- [x] test_grievance_tickets_create_new_tickets → NEW `test_grievance_tickets.py::test_create_new_ticket[<category>-<issue type>]` (also checks the programme, the author and the submission channel)
- [x] test_grievance_tickets_create_new_tickets_social_program → NEW `test_grievance_tickets.py::test_social_worker_programme_disables_household_data_change_types` (its own test: it checks the issue type list, not a created ticket; asserts the options in the order shown)
- [x] test_grievance_tickets_create_new_ticket_data_change_add_individual_all_fields → NEW `test_data_change_tickets.py::test_add_member_with_all_fields` (also checks the entered member data on the details page and in the ticket)
- [x] test_grievance_tickets_create_new_ticket_data_change_add_individual_mandatory_fields → NEW `test_data_change_tickets.py::test_add_member_with_mandatory_fields` (`test_latin_names_data_change.py` covers the Latin name validation and approval only)
- [x] test_hh_grievance_tickets_create_new_ticket → NEW `test_data_change_tickets.py::test_group_data_update_lists_requested_change` (the parametrize had one case, so it is dropped; checks the field, current and new value cells)
- [x] test_grievance_tickets_create_new_ticket → NEW `test_data_change_tickets.py::test_member_data_update_lists_requested_changes` (one case, parametrize dropped)
- [x] test_grievance_tickets_create_new_tickets_grievance_complaint_partner_related_complaint → NEW `test_grievance_tickets.py::test_create_partner_related_complaint` (not parametrized with the payment complaint: different steps and assertions)
- [x] test_grievance_tickets_create_new_tickets_grievance_complaint_payment_related_complaint → NEW `test_grievance_tickets.py::test_create_payment_related_complaint`
- [x] test_grievance_tickets_look_up_linked_ticket → NEW `test_grievance_tickets.py::test_create_ticket_with_linked_ticket`
- [x] test_grievance_tickets_add_documentation → NEW `test_grievance_tickets.py::test_create_ticket_with_supporting_document`
- [x] test_grievance_tickets_check_identity_verification → NEW `test_data_change_tickets.py::test_identity_verification_shows_household_and_member_data` (exact values; the phone number is not checked, the birth date is checked instead of a `-` substring)
- [x] test_grievance_tickets_edit_tickets_from_main_grievance_page → NEW `test_ticket_list.py::test_bulk_action_updates_selected_tickets[assign|set-priority|set-urgency]` (`test_my_tasks.py::test_bulk_assign_*` covers the My Tasks page, not this list)
- [x] test_grievance_tickets_process_tickets → NEW `test_ticket_processing.py::test_approved_group_data_update_updates_household` (the old final check matched the "0 - 5" label of the KAB row; the updated count is not shown on the household page, so the test checks it in the DB)
- [x] test_grievance_tickets_add_note → NEW `test_ticket_details.py::test_add_note_shows_author_date_and_text`
- [x] test_grievance_tickets_activity_log → NEW `test_ticket_details.py::test_activity_log_shows_status_change`
- [x] test_grievance_tickets_go_to_admin_panel_button → NEW `test_ticket_details.py::test_admin_button_opens_ticket_in_admin_panel`
- [x] test_grievance_tickets_needs_adjudication → NEW `test_ticket_processing.py::test_needs_adjudication_decisions_on_ticket_details` (`test_needs_adjudication_management.py` covers the NA Tickets Management page, not the ticket details table)
- [x] test_grievance_tickets_create_new_error → NEW `test_grievance_tickets.py::test_next_is_disabled_until_category_is_selected`
- [x] test_grievance_tickets_individual_data_update_with_photo → NEW `test_data_change_tickets.py::test_member_data_update_with_photo` (not parametrized with adding a member: the forms differ)
- [x] test_grievance_tickets_add_individual_with_photo → NEW `test_data_change_tickets.py::test_add_member_with_photo`
- [x] Delete `page_object/grievance/new_ticket.py`, `page_object/programme_population/` and the `page_grievance_new_ticket` / `page_households*` / `page_individuals` fixtures.
- [x] Delete the rest of `page_object/grievance/` (`details_grievance_page.py`, `grievance_tickets.py`) and the `page_grievance_tickets` / `page_grievance_details_page` fixtures

### 21. Old infrastructure cleanup (after the counter reaches 152/152)
- [x] Delete `tests/e2e/page_object/` (incl. `base_components.py`), `tests/e2e/helpers/helper.py`, `helpers/fixtures.py`, `helpers/date_time_format.py`, `tools/tag_name_finder.py`, and the old suite's X11 container (`tools/Dockerfile`, `tools/docker-compose.yml`). `helpers/date_picker.py` and the data files in `helpers/` stay: the new suite uses them
- [x] Strip `tests/e2e/conftest.py` of `driver`, the autouse `browser`, `login`, `create_session`, `screenshot_path`/`download_path`/`clear_downloaded_files`, the screenshot/`attach` report hook, and the unused `--mapping` option, `get_redis_host` and `dedup_engine_stub`. Kept the DB/cache autouse fixtures, the seed data and `live_server_with_static`.
- [x] Remove the "Existing raw Selenium tests…" note from `SELENIUM_E2E_PATTERNS.md`, update `tests/e2e/README.md`
- [x] Check CI / tox / compose files (`compose.selenium.yml`, `.github/workflows`) for paths to old dirs: the CI artifact uploaded `tests/e2e/output_data/`, which nothing writes, and now uploads `latest_logs/` (SeleniumBase failure screenshots) and `tests/build/report/`; `test_durations.json` lost its 163 entries for deleted tests
- [ ] Final: `tox -e tests -- pytest --no-migrations --create-db --headless tests/e2e`, `tox -e lint`, `tox -e mypy` green; the recount command prints 0
