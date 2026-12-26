"""Unit tests for ApplyFlowService submit flow, confirmation detection, and locator wiring."""

from __future__ import annotations

from unittest.mock import MagicMock

from selenium.webdriver.common.by import By

from easy_apply_automator.services.apply_flow_service import ApplyFlowService


def _make_submit_flow_service(
    page_source: str = "",
    modal: MagicMock | None = None,
    locator_overrides: dict | None = None,
    clickable_returns: dict | None = None,
) -> ApplyFlowService:
    bot = MagicMock()
    browser = MagicMock()
    browser.page_source = page_source
    browser.current_url = "https://www.linkedin.com/jobs/view/12345/"
    browser.find_elements.return_value = []
    bot.browser = browser

    if locator_overrides is not None:
        bot.locator = locator_overrides
    else:
        bot.locator = {
            "next": (By.CSS_SELECTOR, "button[aria-label='Continue to next step']"),
            "review": (By.CSS_SELECTOR, "button[aria-label='Review your application']"),
            "submit": (By.CSS_SELECTOR, "button[aria-label='Submit application']"),
        }

    click_map = clickable_returns or {}

    def _find_clickable_side_effect(selectors, root=None):
        for by, val in selectors:
            if (by, val) in click_map:
                return click_map[(by, val)]
        return None

    bot._find_clickable.side_effect = _find_clickable_side_effect
    bot._safe_click.return_value = True

    svc = ApplyFlowService.__new__(ApplyFlowService)
    svc.bot = bot

    if modal is not None:
        svc.find_easy_apply_modal = MagicMock(return_value=modal)  # type: ignore[assignment]
    else:
        svc.find_easy_apply_modal = MagicMock(return_value=None)  # type: ignore[assignment]

    return svc


class TestIsSubmitConfirmationState:
    def test_detects_standard_confirmation_phrases(self):
        phrases = [
            "Your application was submitted to ACME Corp.",
            "Application sent successfully!",
            "Your application has been sent.",
            "Thanks for applying!",
            "Thank you for applying to this role.",
            "Application received.",
        ]
        for phrase in phrases:
            svc = _make_submit_flow_service(page_source=f"<div>{phrase}</div>")
            assert svc.is_submit_confirmation_state() is True, f"Failed for phrase: {phrase}"

    def test_returns_false_for_regular_form_page(self):
        html = "<div>Contact information step 1 of 3</div>"
        svc = _make_submit_flow_service(page_source=html)
        assert svc.is_submit_confirmation_state() is False

    def test_structural_modal_confirmation_state(self):
        modal = MagicMock()
        modal.get_attribute.return_value = "<div>Your application went to Google</div>"

        svc = _make_submit_flow_service(modal=modal)
        assert svc.is_submit_confirmation_state() is True

    def test_structural_modal_done_button_no_fields(self):
        modal = MagicMock()
        modal.get_attribute.return_value = "<div>Modal Content</div>"

        done_btn = MagicMock()
        done_btn.text = "Done"

        def modal_find_elements(by, value):
            if by == By.TAG_NAME and value == "button":
                return [done_btn]
            return []

        modal.find_elements.side_effect = modal_find_elements

        svc = _make_submit_flow_service(modal=modal)
        assert svc.is_submit_confirmation_state() is True


class TestGetActionSelectorsAndLocatorsWiring:
    def test_get_action_selectors_prioritizes_custom_locator(self):
        custom_submit = (By.CSS_SELECTOR, "button.custom-submit-btn")
        svc = _make_submit_flow_service(locator_overrides={"submit": custom_submit})
        selectors = svc._get_action_selectors("submit")
        assert selectors[0] == custom_submit
        assert len(selectors) > 1

    def test_resolve_step_action_uses_custom_locators(self):
        custom_next = (By.XPATH, "//button[@id='custom-next']")
        svc = _make_submit_flow_service(locator_overrides={"next": custom_next})
        action, selectors = svc._resolve_step_action("next")
        assert action == "next"
        assert selectors[0] == custom_next

    def test_detect_easy_apply_state_resolves_via_locators(self):
        custom_submit = (By.XPATH, "//button[@id='my-submit']")
        btn_mock = MagicMock()
        svc = _make_submit_flow_service(
            locator_overrides={"submit": custom_submit},
            clickable_returns={custom_submit: btn_mock},
        )
        state, details = svc.detect_easy_apply_state()
        assert state == "submit"


class TestHandleSubmitAction:
    def test_handle_submit_action_success_when_modal_closed(self):
        svc = _make_submit_flow_service(modal=None)
        submitted, clicked = svc._handle_submit_action(submit_clicked=False)
        assert submitted is True
        assert clicked is True

    def test_handle_submit_action_success_when_confirmation_detected(self):
        svc = _make_submit_flow_service(page_source="<div>Your application was sent</div>")
        submitted, clicked = svc._handle_submit_action(submit_clicked=False)
        assert submitted is True
        assert clicked is True


class TestFindEasyApplyModalSDUI:
    def test_find_easy_apply_modal_detects_sdui_dialog(self):
        bot = MagicMock()
        browser = MagicMock()
        browser.window_handles = ["handle1"]
        modal_mock = MagicMock()
        modal_mock.is_displayed.return_value = True

        def find_elements_side_effect(by, selector):
            if "data-sdui-screen" in selector:
                return [modal_mock]
            return []

        browser.find_elements.side_effect = find_elements_side_effect
        bot.browser = browser

        svc = ApplyFlowService.__new__(ApplyFlowService)
        svc.bot = bot

        found = svc.find_easy_apply_modal()
        assert found is modal_mock


class TestRetryOpenApplyFlowDirectFallback:
    def test_retry_navigates_to_direct_apply_url_when_available(self):
        bot = MagicMock()
        browser = MagicMock()
        browser.current_url = "https://www.linkedin.com/jobs/view/4454749634/"
        browser.find_elements.return_value = []
        bot.browser = browser
        bot.current_job_id = "4454749634"
        bot.get_easy_apply_button.return_value = False

        svc = ApplyFlowService.__new__(ApplyFlowService)
        svc.bot = bot
        # First check False, on navigation becomes True
        svc.wait_for_apply_flow_ready = MagicMock(return_value=(True, "modal"))

        ok, mode = svc.retry_open_apply_flow()
        assert ok is True
        assert "retry_direct_apply_url" in mode
        browser.get.assert_called_with("https://www.linkedin.com/jobs/view/4454749634/apply/")


class TestFixesForSubmitFlowAndSearchPaginationLeak:
    def test_detect_easy_apply_state_does_not_classify_next_as_submit(self):
        next_button = MagicMock()
        next_button.text = "Next"
        next_button.get_attribute.return_value = "Continue to next step"

        modal = MagicMock()
        svc = _make_submit_flow_service(
            modal=modal,
            clickable_returns={
                (By.CSS_SELECTOR, "button[aria-label*='Continue to next step']:not(.artdeco-pagination__button--next):not([data-testid*='pagination'])"): next_button,
            },
        )
        svc.get_easy_apply_progress = MagicMock(return_value=0)
        state, details = svc.detect_easy_apply_state()
        assert state == "next"
        assert details["has_submit"] is False
        assert details["has_next"] is True

    def test_search_results_page_without_modal_returns_outside_modal(self):
        svc = _make_submit_flow_service(modal=None)
        svc.bot.browser.current_url = "https://www.linkedin.com/jobs/search/?currentJobId=4460685517&start=25"
        state, details = svc.detect_easy_apply_state()
        assert state == "outside_modal"
        assert details["has_modal"] is False
        assert details["has_next"] is False
        assert svc.has_apply_controls() is False

    def test_select_matching_resume_ignores_markdown_file(self):
        svc = _make_submit_flow_service()
        svc.bot.uploads = {"Resume": "resume.md"}
        result = svc._select_matching_resume()
        assert result != "resume.md"

    def test_next_action_selectors_include_continue_applying(self):
        svc = _make_submit_flow_service()
        selectors = svc._get_action_selectors("next")
        selector_strings = [val for _, val in selectors]
        assert any("Continue applying" in s for s in selector_strings)
        assert any("openSDUIApplyFlow" in s for s in selector_strings)


class TestSubmitConfirmationClosedModal:
    def test_detect_easy_apply_state_returns_done_when_page_displays_application_submitted(self):
        # Scenario from job 4471456551: modal closed, page source has "Application status Application submitted now"
        svc = _make_submit_flow_service(
            page_source="<main><div>Application status Application submitted now</div></main>",
            modal=None,
        )
        svc.bot.browser.current_url = "https://www.linkedin.com/jobs/view/4471456551/"
        state, details = svc.detect_easy_apply_state()
        assert state == "done"
        assert details["is_confirmation"] is True


class TestStalledStepFastFail:
    def test_handle_stalled_step_breaks_after_multiple_unchanged_loops(self):
        svc = _make_submit_flow_service()
        svc.collect_apply_stall_diagnostics = MagicMock(return_value={
            "validation_errors": ["This field is required"],
            "required_empty_count": 0,
            "unanswered_radios_count": 1,
        })
        svc.recover_validation_blockers = MagicMock(return_value=0)

        # Attempt 1: recovery attempted, does not break yet
        should_break, rec_attempts, unchanged, last_t = svc._handle_stalled_step(
            state="review", progress=None, loop=5, recovery_attempts=0, unchanged_loops=3, last_transition=100.0
        )
        assert should_break is False

        # Attempt 2: unchanged_loops >= 4 and recovery failed to clear it -> fast-fail!
        should_break, rec_attempts, unchanged, last_t = svc._handle_stalled_step(
            state="review", progress=None, loop=6, recovery_attempts=1, unchanged_loops=4, last_transition=100.0
        )
        assert should_break is True


class TestCollectApplyStallDiagnostics:
    def test_diagnostics_detects_unanswered_radios_and_sdui_errors(self):
        svc = _make_submit_flow_service()
        rg_mock = MagicMock()
        rg_mock.is_displayed.return_value = True

        r1 = MagicMock()
        r1.is_selected.return_value = False
        r1.get_attribute.return_value = "false"
        rg_mock.find_elements.return_value = [r1]

        err_mock = MagicMock()
        err_mock.is_displayed.return_value = True
        err_mock.text = "Please answer this question"

        def browser_find_elements(by, sel):
            if "role='radiogroup'" in sel:
                return [rg_mock]
            if "error-message" in sel or "alert" in sel:
                return [err_mock]
            return []

        svc.bot.browser.find_elements.side_effect = browser_find_elements
        diag = svc.collect_apply_stall_diagnostics(state="review", progress=None, loop=3)

        assert diag["unanswered_radios_count"] == 1
        assert "Please answer this question" in diag["validation_errors"]


class TestSDUIConfirmationAndPaginationRegression:
    def test_open_modal_ignores_background_page_source_confirmation(self):
        modal = MagicMock()
        modal.text = "Contact info\nEmail address\nPhone"
        modal.get_attribute.return_value = "<div>Contact info</div>"
        modal.find_elements.return_value = []

        svc = _make_submit_flow_service(
            page_source="<div>Application status Application submitted now</div>",
            modal=modal,
        )
        assert svc.is_submit_confirmation_state() is False

    def test_detect_state_does_not_return_done_with_active_next_and_low_progress(self):
        modal = MagicMock()
        modal.text = "Application submitted"
        modal.get_attribute.return_value = "<div>Application submitted</div>"
        modal.find_elements.return_value = []

        next_btn = MagicMock()
        next_btn.text = "Next"
        next_btn.get_attribute.return_value = "Continue to next step"

        next_selector = (
            By.CSS_SELECTOR,
            "button[aria-label*='Continue to next step']:not(.artdeco-pagination__button--next):not([data-testid*='pagination'])",
        )
        svc = _make_submit_flow_service(
            page_source="<div>Application submitted</div>",
            modal=modal,
            clickable_returns={next_selector: next_btn},
        )
        svc.get_easy_apply_progress = MagicMock(return_value=20)
        state, details = svc.detect_easy_apply_state()
        assert state == "next"
        assert details["is_confirmation"] is False
        assert details["has_next"] is True

    def test_modal_with_dismiss_button_and_no_native_inputs_is_not_confirmation(self):
        modal = MagicMock()
        modal.text = "Step 1: Select resume"
        modal.get_attribute.return_value = "<div>Select resume</div>"

        dismiss_btn = MagicMock()
        dismiss_btn.text = "Dismiss"

        def modal_find_elements(by, value):
            if by == By.TAG_NAME and value == "button":
                return [dismiss_btn]
            return []

        modal.find_elements.side_effect = modal_find_elements
        svc = _make_submit_flow_service(modal=modal)
        assert svc.is_submit_confirmation_state() is False

    def test_find_action_button_excludes_sdui_pagination_and_stays_scoped_to_modal(self):
        modal = MagicMock()
        pagination_btn = MagicMock()
        pagination_btn.get_attribute.side_effect = (
            lambda attr: "pagination-controls-next-button-visible" if attr == "data-testid" else ""
        )

        def find_clickable(selectors, root=None):
            if root is modal:
                return None
            return pagination_btn

        svc = _make_submit_flow_service(modal=modal)
        svc.bot._find_clickable.side_effect = find_clickable
        assert svc._find_action_button("next", container=modal) is None
        assert svc._find_action_button("next", container=None) is None

    def test_next_action_selectors_exclude_sdui_pagination(self):
        svc = _make_submit_flow_service()
        selectors = svc._get_action_selectors("next")
        assert any("pagination" in val for _, val in selectors)

    def test_post_redirect_confirmation_recovers_missing_submit_button_violation(self):
        import time

        svc = _make_submit_flow_service(
            page_source="<main><h2>Application status</h2><p>Application submitted</p><p>now</p></main>",
            modal=None,
        )
        svc.bot.max_apply_seconds = 30
        svc.bot.config = MagicMock()
        svc.bot.config.follow_company_required = False
        svc.get_easy_apply_progress = MagicMock(return_value=100)
        svc.detect_easy_apply_state = MagicMock(
            return_value=("submit", {"has_modal": False, "has_submit": True, "has_review": False, "has_next": False, "is_confirmation": False, "action_button": MagicMock()})
        )
        svc.fill_step_form_fields = MagicMock()
        svc._try_upload_documents = MagicMock()
        svc._resolve_step_action = MagicMock(return_value=("submit", []))
        svc.validate_final_submission_invariants = MagicMock(
            return_value=(False, ["application_page_unexpected_state: submit button not found"], {})
        )

        submitted = svc._run_apply_step_loop(loop=0, last_progress=50, last_transition_at=time.time())
        assert submitted is True




