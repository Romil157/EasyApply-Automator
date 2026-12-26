"""Lever Applicant Tracking System (ATS) form automation adapter."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from selenium.webdriver.common.by import By

from .base import ATSApplicationResult, BaseATSAdapter, InvariantReport

logger = logging.getLogger(__name__)


class LeverAdapter(BaseATSAdapter):
    """Adapter for jobs.lever.co job posting and application forms."""

    name: str = "lever"

    DOMAINS = (
        "jobs.lever.co",
        "lever.co",
    )

    def can_handle(self, url: str) -> bool:
        """Returns True if the URL points to a Lever hosted job board."""
        u = (url or "").lower()
        return any(d in u for d in self.DOMAINS)

    def fill_application(
        self,
        driver: Any,
        job_metadata: Any,
        qa_engine: Any,
        config: Any,
    ) -> ATSApplicationResult:
        """Fills out a Lever application form with candidate information."""
        try:
            full_name = getattr(config, "full_name", "") or ""
            first_name = getattr(config, "first_name", "") or ""
            last_name = getattr(config, "last_name", "") or ""
            if not full_name and (first_name or last_name):
                full_name = f"{first_name} {last_name}".strip()

            email = getattr(config, "form_email", "") or getattr(config, "username", "") or ""
            phone = getattr(config, "phone_number", "") or ""
            linkedin_url = getattr(config, "linkedin_profile_url", "") or ""
            github_url = getattr(config, "github_url", "") or ""

            # Ensure we are on the /apply page or application form is visible
            self._ensure_apply_form_visible(driver)

            # 1. Fill Primary Candidate Info
            self._fill_text_input(driver, ["input[name='name']", "#name"], full_name)
            self._fill_text_input(driver, ["input[name='email']", "#email", "input[type='email']"], email)
            self._fill_text_input(driver, ["input[name='phone']", "#phone", "input[type='tel']"], phone)

            # 2. Fill Social Profile URLs
            if linkedin_url:
                self._fill_text_input(driver, ["input[name='urls[LinkedIn]']", "input[name*='linkedin' i]"], linkedin_url)
            if github_url:
                self._fill_text_input(driver, ["input[name='urls[GitHub]']", "input[name*='github' i]"], github_url)

            # 3. Attach Resume File
            self._attach_resume(driver, config)

            # 4. Answer Custom Screening Cards & Questions
            self._answer_custom_questions(driver, qa_engine)

            # 5. Verify Pre-Submission Invariants
            report = self.validate_invariants(driver)
            if not report.valid:
                return ATSApplicationResult(
                    success=False,
                    provider=self.name,
                    reason="invariant_violations",
                    details={
                        "violations": report.violations,
                        "missing_fields": report.missing_required_fields,
                        "unresolved_errors": report.unresolved_errors,
                    },
                )

            # 6. Check Dry-Run Mode
            dry_run = bool(getattr(getattr(config, "runtime", None), "dry_run", False))
            if dry_run:
                logger.info("[DRY RUN] Lever form filled and verified; skipping submit button.")
                return ATSApplicationResult(
                    success=True,
                    provider=self.name,
                    reason="dry_run_success",
                    dry_run=True,
                    details={"status": "verified"},
                )

            # 7. Submit Application
            submit_ok = self._click_submit(driver)
            return ATSApplicationResult(
                success=submit_ok,
                provider=self.name,
                reason="submitted" if submit_ok else "submit_click_failed",
                submitted=submit_ok,
            )

        except Exception as exc:
            logger.error(f"Lever application filling failed: {exc}")
            return ATSApplicationResult(
                success=False,
                provider=self.name,
                reason=f"exception: {exc}",
                details={"error": str(exc)},
            )

    def validate_invariants(self, driver: Any) -> InvariantReport:
        """Verifies that all required fields are populated and no validation errors exist."""
        violations: list[str] = []
        missing_fields: list[str] = []
        unresolved_errors: list[str] = []

        try:
            # Check required elements
            required_elements = driver.find_elements(
                By.CSS_SELECTOR,
                "input[required], select[required], textarea[required], [aria-required='true']",
            )
            for el in required_elements:
                if not el.is_displayed():
                    continue
                tag = (el.tag_name or "").lower()
                val = str(el.get_attribute("value") or "").strip()
                name = el.get_attribute("name") or el.get_attribute("id") or "unnamed_field"

                if tag in ("input", "textarea") and not val:
                    missing_fields.append(name)
                elif tag == "select" and (not val or val.lower() in ("select", "choose", "-1")):
                    missing_fields.append(name)

            if missing_fields:
                violations.append(f"Missing required fields: {', '.join(missing_fields)}")

            # Check visible Lever validation errors
            error_elements = driver.find_elements(
                By.CSS_SELECTOR,
                ".application-error, .error-message, [aria-invalid='true'], .error",
            )
            for err in error_elements:
                if err.is_displayed() and err.text.strip():
                    unresolved_errors.append(err.text.strip())

            if unresolved_errors:
                violations.append(f"Inline validation errors: {'; '.join(unresolved_errors)}")

        except Exception as exc:
            violations.append(f"Diagnostic error during invariant check: {exc}")

        return InvariantReport(
            valid=(len(violations) == 0),
            violations=violations,
            missing_required_fields=missing_fields,
            unresolved_errors=unresolved_errors,
        )

    def _ensure_apply_form_visible(self, driver: Any) -> None:
        """Navigates to application form if current URL is the job description overview."""
        try:
            curr_url = (driver.current_url or "").lower()
            if not curr_url.endswith("/apply") and not driver.find_elements(By.CSS_SELECTOR, "form#application-form"):
                apply_links = driver.find_elements(By.CSS_SELECTOR, "a.postings-btn[href*='/apply']")
                if apply_links and apply_links[0].is_displayed():
                    apply_links[0].click()
        except Exception:
            pass

    def _fill_text_input(self, driver: Any, selectors: list[str], value: str) -> bool:
        """Fills a single text input matching any of the specified CSS selectors."""
        if not value:
            return False
        for selector in selectors:
            try:
                elements = driver.find_elements(By.CSS_SELECTOR, selector)
                for el in elements:
                    if el.is_displayed() and el.is_enabled():
                        el.clear()
                        el.send_keys(value)
                        return True
            except Exception:
                continue
        return False

    def _attach_resume(self, driver: Any, config: Any) -> bool:
        """Locates Lever resume file input and attaches resume."""
        uploads = getattr(config, "uploads", {}) or {}
        resume_file = uploads.get("Resume") or "resume.md"

        candidates = [
            Path(resume_file),
            Path(resume_file).with_suffix(".pdf"),
            Path("resume.pdf"),
            Path("resume.docx"),
            Path("resume.md"),
        ]

        target_file: Path | None = None
        for cand in candidates:
            if cand.exists():
                target_file = cand.resolve()
                break

        if not target_file:
            return False

        try:
            file_inputs = driver.find_elements(
                By.CSS_SELECTOR, "input[type='file'][name*='resume' i], input[type='file']"
            )
            for fi in file_inputs:
                fi.send_keys(str(target_file))
                return True
        except Exception as exc:
            logger.debug(f"Lever resume upload failed: {exc}")
        return False

    def _answer_custom_questions(self, driver: Any, qa_engine: Any) -> None:
        """Fills custom question textareas and dropdowns in Lever application cards."""
        if qa_engine is None:
            return

        try:
            # Custom questions textareas
            textareas = driver.find_elements(By.CSS_SELECTOR, "textarea[name*='cards'], .application-question textarea")
            for ta in textareas:
                if not ta.is_displayed() or not ta.is_enabled():
                    continue
                if ta.get_attribute("value"):
                    continue

                # Question label
                label_text = ""
                parent = ta.find_element(By.XPATH, "./ancestor::div[contains(@class, 'application-question')]")
                if parent:
                    label_el = parent.find_elements(By.CSS_SELECTOR, ".text, label")
                    if label_el:
                        label_text = label_el[0].text

                if not label_text:
                    label_text = ta.get_attribute("placeholder") or ""

                if label_text:
                    ans = qa_engine.ans_question(label_text)
                    if ans:
                        ta.send_keys(ans)

            # EEO / Demographics selects
            selects = driver.find_elements(By.CSS_SELECTOR, "select")
            for sel in selects:
                if not sel.is_displayed() or not sel.is_enabled():
                    continue
                label_text = sel.get_attribute("name") or sel.get_attribute("aria-label") or ""
                if label_text:
                    ans = qa_engine.ans_question(label_text)
                    if ans:
                        for opt in sel.find_elements(By.TAG_NAME, "option"):
                            if ans.lower() in (opt.text or "").lower():
                                opt.click()
                                break
        except Exception as exc:
            logger.debug(f"Error answering Lever custom questions: {exc}")

    def _click_submit(self, driver: Any) -> bool:
        """Clicks the final submit application button on the Lever form."""
        submit_selectors = [
            "#btn-submit",
            "button[data-qa='btn-submit']",
            "button[type='submit']",
            "button.postings-btn",
        ]
        for sel in submit_selectors:
            try:
                buttons = driver.find_elements(By.CSS_SELECTOR, sel)
                for btn in buttons:
                    if btn.is_displayed() and btn.is_enabled():
                        btn.click()
                        return True
            except Exception:
                continue
        return False
