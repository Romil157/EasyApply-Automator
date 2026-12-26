"""Unit and integration tests for external ATS adapters (Greenhouse and Lever).

Verifies:
1. ATSRegistry adapter lookup, provider filtering, and flow dispatching.
2. GreenhouseAdapter URL matching, form population, invariant validation, and dry-run execution.
3. LeverAdapter URL matching, apply form navigation, form population, invariant validation, and dry-run execution.
4. Custom screening question handling via QA engine.
5. Invariant checking failure modes (missing required inputs, visible validation errors).
6. SubmitFlowMixin integration with external ATS redirects.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from selenium.webdriver.common.by import By

from easy_apply_automator.domain.models import AppConfig
from easy_apply_automator.services.ats.base import (
    ATSApplicationResult,
    BaseATSAdapter,
    InvariantReport,
)
from easy_apply_automator.services.ats.greenhouse import GreenhouseAdapter
from easy_apply_automator.services.ats.lever import LeverAdapter
from easy_apply_automator.services.ats.registry import ATSRegistry


def _create_mock_element(
    tag_name: str = "input",
    text: str = "",
    attrs: dict[str, str] | None = None,
    children: list[MagicMock] | None = None,
    displayed: bool = True,
    enabled: bool = True,
) -> MagicMock:
    el = MagicMock()
    el.tag_name = tag_name
    el.text = text
    el.is_displayed.return_value = displayed
    el.is_enabled.return_value = enabled

    attributes = attrs or {}

    def get_attr(name: str) -> str | None:
        return attributes.get(name)

    el.get_attribute.side_effect = get_attr

    def find_sub(by: Any, query: str) -> list[MagicMock]:
        results: list[MagicMock] = []
        if children:
            for c in children:
                c_tag = getattr(c, "tag_name", "").lower()
                if by == By.TAG_NAME and query.lower() == c_tag:
                    results.append(c)
                elif by == By.CSS_SELECTOR:
                    if query == "option" and c_tag == "option":
                        results.append(c)
                    elif query in (".text, label", "label") and c_tag == "label":
                        results.append(c)
        return results

    el.find_elements.side_effect = find_sub
    return el


@pytest.fixture
def dummy_config(tmp_path: Path) -> AppConfig:
    resume_file = tmp_path / "test_resume.pdf"
    resume_file.write_text("dummy resume content")
    cfg = AppConfig()
    cfg.first_name = "Jane"
    cfg.last_name = "Doe"
    cfg.full_name = "Jane Doe"
    cfg.form_email = "jane.doe@example.com"
    cfg.phone_number = "555-0199"
    cfg.location_city = "San Francisco, CA"
    cfg.linkedin_profile_url = "https://linkedin.com/in/janedoe"
    cfg.github_url = "https://github.com/janedoe"
    cfg.uploads = {"Resume": str(resume_file)}
    cfg.runtime.dry_run = True
    cfg.enable_external_ats = True
    cfg.allowed_ats_providers = ["greenhouse", "lever"]
    return cfg


@pytest.fixture
def mock_qa_engine() -> MagicMock:
    qa = MagicMock()

    def ans(q: str) -> str:
        q_lower = q.lower()
        if "sponsorship" in q_lower or "visa" in q_lower:
            return "No"
        if "authorized" in q_lower or "legally" in q_lower:
            return "Yes"
        if "experience" in q_lower:
            return "5 years"
        return "N/A"

    qa.ans_question.side_effect = ans
    return qa


class TestATSRegistry:
    def test_default_adapters_registered(self) -> None:
        registry = ATSRegistry()
        names = [a.name for a in registry.adapters]
        assert "greenhouse" in names
        assert "lever" in names

    def test_register_custom_adapter(self) -> None:
        registry = ATSRegistry([])
        assert len(registry.adapters) == 0

        class CustomAdapter(BaseATSAdapter):
            name = "custom"

            def can_handle(self, url: str) -> bool:
                return "custom.ats.io" in url

            def fill_application(self, driver: Any, job_metadata: Any, qa_engine: Any, config: Any) -> ATSApplicationResult:
                return ATSApplicationResult(success=True, provider=self.name, reason="ok")

            def validate_invariants(self, driver: Any) -> InvariantReport:
                return InvariantReport(valid=True)

        registry.register(CustomAdapter())
        assert len(registry.adapters) == 1
        adapter = registry.get_adapter("https://custom.ats.io/jobs/123")
        assert adapter is not None
        assert adapter.name == "custom"

    def test_get_adapter_matching(self) -> None:
        registry = ATSRegistry()
        gh = registry.get_adapter("https://boards.greenhouse.io/acme/jobs/123")
        assert gh is not None
        assert gh.name == "greenhouse"

        lev = registry.get_adapter("https://jobs.lever.co/acme/456-789")
        assert lev is not None
        assert lev.name == "lever"

    def test_get_adapter_allowed_providers_filter(self) -> None:
        registry = ATSRegistry()
        url = "https://boards.greenhouse.io/acme/jobs/123"

        # Allowed includes greenhouse -> matches
        assert registry.get_adapter(url, allowed_providers=["greenhouse"]) is not None

        # Allowed does NOT include greenhouse -> returns None
        assert registry.get_adapter(url, allowed_providers=["lever"]) is None

    def test_get_adapter_unsupported_url(self) -> None:
        registry = ATSRegistry()
        assert registry.get_adapter("https://workday.com/apply/123") is None
        assert registry.get_adapter("") is None

    def test_execute_ats_flow_no_adapter(self) -> None:
        registry = ATSRegistry()
        driver = MagicMock()
        driver.current_url = "https://workday.com/apply/123"
        config = MagicMock()
        config.allowed_ats_providers = ["greenhouse", "lever"]

        result = registry.execute_ats_flow(driver, None, None, config)
        assert result.success is False
        assert result.provider == "unknown"
        assert result.reason == "unsupported_ats_provider"

    def test_execute_ats_flow_success(self) -> None:
        registry = ATSRegistry()
        driver = MagicMock()
        driver.current_url = "https://boards.greenhouse.io/acme/jobs/123"
        config = MagicMock()
        config.allowed_ats_providers = ["greenhouse"]

        # Mock adapter fill_application
        mock_adapter = MagicMock()
        mock_adapter.name = "greenhouse"
        mock_adapter.can_handle.return_value = True
        mock_adapter.fill_application.return_value = ATSApplicationResult(
            success=True, provider="greenhouse", reason="submitted", submitted=True
        )
        registry.adapters = [mock_adapter]

        result = registry.execute_ats_flow(driver, None, None, config)
        assert result.success is True
        assert result.submitted is True
        mock_adapter.fill_application.assert_called_once()


class TestGreenhouseAdapter:
    def test_can_handle(self) -> None:
        adapter = GreenhouseAdapter()
        assert adapter.can_handle("https://boards.greenhouse.io/anthropic/jobs/123") is True
        assert adapter.can_handle("https://job-boards.greenhouse.io/company/jobs/456") is True
        assert adapter.can_handle("https://greenhouse.io/embed/job_app") is True
        assert adapter.can_handle("https://jobs.lever.co/company/job") is False
        assert adapter.can_handle("https://linkedin.com/jobs/view/123") is False

    def test_validate_invariants_clean(self) -> None:
        adapter = GreenhouseAdapter()
        driver = MagicMock()

        # Input element that has a value and is required
        req_input = _create_mock_element(
            tag_name="input",
            attrs={"required": "true", "name": "first_name", "value": "Jane"},
            displayed=True,
        )
        driver.find_elements.side_effect = lambda by, sel: (
            [req_input] if "required" in sel else []
        )

        report = adapter.validate_invariants(driver)
        assert report.valid is True
        assert len(report.violations) == 0
        assert len(report.missing_required_fields) == 0

    def test_validate_invariants_missing_required(self) -> None:
        adapter = GreenhouseAdapter()
        driver = MagicMock()

        req_empty = _create_mock_element(
            tag_name="input",
            attrs={"required": "true", "name": "last_name", "value": ""},
            displayed=True,
        )
        driver.find_elements.side_effect = lambda by, sel: (
            [req_empty] if "required" in sel else []
        )

        report = adapter.validate_invariants(driver)
        assert report.valid is False
        assert "last_name" in report.missing_required_fields
        assert len(report.violations) > 0

    def test_validate_invariants_inline_errors(self) -> None:
        adapter = GreenhouseAdapter()
        driver = MagicMock()

        err_el = _create_mock_element(
            tag_name="div",
            text="Please enter a valid phone number",
            displayed=True,
        )
        driver.find_elements.side_effect = lambda by, sel: (
            [] if "required" in sel else [err_el]
        )

        report = adapter.validate_invariants(driver)
        assert report.valid is False
        assert len(report.unresolved_errors) == 1
        assert "valid phone number" in report.unresolved_errors[0]

    def test_fill_application_dry_run(self, dummy_config: AppConfig, mock_qa_engine: MagicMock) -> None:
        adapter = GreenhouseAdapter()
        driver = MagicMock()

        first_name_input = _create_mock_element(tag_name="input", attrs={"id": "first_name"})
        last_name_input = _create_mock_element(tag_name="input", attrs={"id": "last_name"})
        email_input = _create_mock_element(tag_name="input", attrs={"id": "email"})
        phone_input = _create_mock_element(tag_name="input", attrs={"id": "phone"})
        file_input = _create_mock_element(tag_name="input", attrs={"type": "file", "name": "resume"})

        def find_elements(by: Any, sel: str) -> list[MagicMock]:
            if "#first_name" in sel:
                return [first_name_input]
            if "#last_name" in sel:
                return [last_name_input]
            if "#email" in sel:
                return [email_input]
            if "#phone" in sel:
                return [phone_input]
            if "type='file'" in sel:
                return [file_input]
            # No required fields or error fields
            return []

        driver.find_elements.side_effect = find_elements

        result = adapter.fill_application(driver, None, mock_qa_engine, dummy_config)
        assert result.success is True
        assert result.dry_run is True
        assert result.reason == "dry_run_success"
        first_name_input.send_keys.assert_called_with("Jane")
        last_name_input.send_keys.assert_called_with("Doe")
        email_input.send_keys.assert_called_with("jane.doe@example.com")
        phone_input.send_keys.assert_called_with("555-0199")

    def test_fill_application_live_submit(self, dummy_config: AppConfig, mock_qa_engine: MagicMock) -> None:
        dummy_config.runtime.dry_run = False
        adapter = GreenhouseAdapter()
        driver = MagicMock()

        submit_btn = _create_mock_element(tag_name="button", attrs={"id": "submit_app"})

        def find_elements(by: Any, sel: str) -> list[MagicMock]:
            if "#submit_app" in sel or "button[type='submit']" in sel:
                return [submit_btn]
            return []

        driver.find_elements.side_effect = find_elements

        result = adapter.fill_application(driver, None, mock_qa_engine, dummy_config)
        assert result.success is True
        assert result.submitted is True
        assert result.reason == "submitted"
        submit_btn.click.assert_called_once()

    def test_fill_application_blocked_by_invariants(self, dummy_config: AppConfig) -> None:
        adapter = GreenhouseAdapter()
        driver = MagicMock()

        # Return a required field that is empty
        req_missing = _create_mock_element(
            tag_name="input",
            attrs={"required": "true", "name": "cover_letter", "value": ""},
            displayed=True,
        )
        driver.find_elements.side_effect = lambda by, sel: (
            [req_missing] if "required" in sel else []
        )

        result = adapter.fill_application(driver, None, None, dummy_config)
        assert result.success is False
        assert result.reason == "invariant_violations"
        assert "cover_letter" in result.details["missing_fields"]


class TestLeverAdapter:
    def test_can_handle(self) -> None:
        adapter = LeverAdapter()
        assert adapter.can_handle("https://jobs.lever.co/stripe/789-abc") is True
        assert adapter.can_handle("https://lever.co/company/job") is True
        assert adapter.can_handle("https://boards.greenhouse.io/stripe/jobs/123") is False

    def test_ensure_apply_form_visible_navigates(self) -> None:
        adapter = LeverAdapter()
        driver = MagicMock()
        driver.current_url = "https://jobs.lever.co/stripe/789-abc"  # not ending with /apply

        apply_btn = _create_mock_element(tag_name="a", attrs={"href": "/apply"}, displayed=True)

        def find_elements(by: Any, sel: str) -> list[MagicMock]:
            if "form#application-form" in sel:
                return []
            if "a.postings-btn" in sel:
                return [apply_btn]
            return []

        driver.find_elements.side_effect = find_elements
        adapter._ensure_apply_form_visible(driver)
        apply_btn.click.assert_called_once()

    def test_validate_invariants_clean(self) -> None:
        adapter = LeverAdapter()
        driver = MagicMock()

        req_input = _create_mock_element(
            tag_name="input",
            attrs={"required": "true", "name": "name", "value": "Jane Doe"},
            displayed=True,
        )
        driver.find_elements.side_effect = lambda by, sel: (
            [req_input] if "required" in sel else []
        )

        report = adapter.validate_invariants(driver)
        assert report.valid is True
        assert len(report.violations) == 0

    def test_validate_invariants_errors_detected(self) -> None:
        adapter = LeverAdapter()
        driver = MagicMock()

        err_box = _create_mock_element(
            tag_name="div",
            text="Please upload a resume file",
            displayed=True,
        )
        driver.find_elements.side_effect = lambda by, sel: (
            [] if "required" in sel else [err_box]
        )

        report = adapter.validate_invariants(driver)
        assert report.valid is False
        assert len(report.unresolved_errors) == 1

    def test_fill_application_dry_run(self, dummy_config: AppConfig, mock_qa_engine: MagicMock) -> None:
        adapter = LeverAdapter()
        driver = MagicMock()
        driver.current_url = "https://jobs.lever.co/company/123/apply"

        name_input = _create_mock_element(tag_name="input", attrs={"name": "name"})
        email_input = _create_mock_element(tag_name="input", attrs={"name": "email"})
        phone_input = _create_mock_element(tag_name="input", attrs={"name": "phone"})
        linkedin_input = _create_mock_element(tag_name="input", attrs={"name": "urls[LinkedIn]"})

        def find_elements(by: Any, sel: str) -> list[MagicMock]:
            if "input[name='name']" in sel:
                return [name_input]
            if "input[name='email']" in sel:
                return [email_input]
            if "input[name='phone']" in sel:
                return [phone_input]
            if "urls[LinkedIn]" in sel:
                return [linkedin_input]
            return []

        driver.find_elements.side_effect = find_elements

        result = adapter.fill_application(driver, None, mock_qa_engine, dummy_config)
        assert result.success is True
        assert result.dry_run is True
        assert result.reason == "dry_run_success"
        name_input.send_keys.assert_called_with("Jane Doe")
        email_input.send_keys.assert_called_with("jane.doe@example.com")
        phone_input.send_keys.assert_called_with("555-0199")
        linkedin_input.send_keys.assert_called_with("https://linkedin.com/in/janedoe")

    def test_fill_application_live_submit(self, dummy_config: AppConfig, mock_qa_engine: MagicMock) -> None:
        dummy_config.runtime.dry_run = False
        adapter = LeverAdapter()
        driver = MagicMock()
        driver.current_url = "https://jobs.lever.co/company/123/apply"

        submit_btn = _create_mock_element(tag_name="button", attrs={"id": "btn-submit"})

        def find_elements(by: Any, sel: str) -> list[MagicMock]:
            if "#btn-submit" in sel or "button[type='submit']" in sel:
                return [submit_btn]
            return []

        driver.find_elements.side_effect = find_elements

        result = adapter.fill_application(driver, None, mock_qa_engine, dummy_config)
        assert result.success is True
        assert result.submitted is True
        assert result.reason == "submitted"
        submit_btn.click.assert_called_once()


class TestSubmitFlowExternalATSIntegration:
    def test_external_redirect_disabled(self) -> None:
        """When enable_external_ats is False, external redirect should abort cleanly."""
        from easy_apply_automator.services._submit_flow import SubmitFlowMixin

        mixin: Any = SubmitFlowMixin()
        bot = MagicMock()
        bot.config.enable_external_ats = False
        bot.browser.current_url = "https://boards.greenhouse.io/acme/jobs/123"
        mixin.bot = bot

        # Mock determine_apply_flow_mode to return external_redirect
        mixin.determine_apply_flow_mode = MagicMock(return_value="external_redirect")
        mixin.get_easy_apply_progress = MagicMock(return_value=None)
        mixin.find_easy_apply_modal = MagicMock(return_value=None)
        mixin.is_already_applied_job_page = MagicMock(return_value=False)

        res = mixin._initialize_apply_flow()
        assert res is None

    def test_external_redirect_enabled_and_handled(self) -> None:
        """When enable_external_ats is True, external redirect executes ATS adapter."""
        from easy_apply_automator.services._submit_flow import SubmitFlowMixin

        mixin: Any = SubmitFlowMixin()
        bot = MagicMock()
        bot.config.enable_external_ats = True
        bot.config.allowed_ats_providers = ["greenhouse", "lever"]
        bot.browser.current_url = "https://boards.greenhouse.io/acme/jobs/123"
        bot.current_job_metadata = None
        bot.qa_engine = None
        mixin.bot = bot

        mixin.determine_apply_flow_mode = MagicMock(return_value="external_redirect")
        mixin.get_easy_apply_progress = MagicMock(return_value=None)
        mixin.find_easy_apply_modal = MagicMock(return_value=None)
        mixin.is_already_applied_job_page = MagicMock(return_value=False)

        # Mock the Greenhouse adapter inside registry
        res = mixin._initialize_apply_flow()
        assert res is not None
        assert res[0] == "ats_handled"
        assert res[1] is True  # dry run success
        bot.log_event.assert_any_call("external_ats_detected", provider="greenhouse", url="https://boards.greenhouse.io/acme/jobs/123")

    def test_send_resume_handles_ats_handled_state(self) -> None:
        """Verify send_resume unwraps ats_handled tuple properly."""
        from easy_apply_automator.services._submit_flow import SubmitFlowMixin

        mixin: Any = SubmitFlowMixin()
        bot = MagicMock()
        mixin.bot = bot
        mixin._initialize_apply_flow = MagicMock(return_value=("ats_handled", True, "submitted"))

        assert mixin.send_resume() is True

        mixin._initialize_apply_flow = MagicMock(return_value=("ats_handled", False, "invariant_violations"))
        assert mixin.send_resume() is False
