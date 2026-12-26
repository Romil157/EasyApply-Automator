"""Greenhouse Applicant Tracking System (ATS) form automation adapter."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from selenium.webdriver.common.by import By

from .base import ATSApplicationResult, BaseATSAdapter, InvariantReport

logger = logging.getLogger(__name__)


class GreenhouseAdapter(BaseATSAdapter):
    """Adapter for boards.greenhouse.io and embedded Greenhouse job application forms."""

    name: str = "greenhouse"

    DOMAINS = (
        "boards.greenhouse.io",
        "job-boards.greenhouse.io",
        "greenhouse.io",
    )

    def can_handle(self, url: str) -> bool:
        """Returns True if the URL points to a Greenhouse hosted or embedded job board."""
        u = (url or "").lower()
        return any(d in u for d in self.DOMAINS)

    def fill_application(
        self,
        driver: Any,
        job_metadata: Any,
        qa_engine: Any,
        config: Any,
    ) -> ATSApplicationResult:
        """Fills out a Greenhouse application form with candidate information."""
        try:
            first_name = getattr(config, "first_name", "") or ""
            last_name = getattr(config, "last_name", "") or ""
            full_name = getattr(config, "full_name", "") or f"{first_name} {last_name}".strip()
            if not first_name and full_name:
                parts = full_name.split()
                first_name = parts[0]
                last_name = " ".join(parts[1:]) if len(parts) > 1 else ""

            email = getattr(config, "form_email", "") or getattr(config, "username", "") or ""
            phone = getattr(config, "phone_number", "") or ""
            city = getattr(config, "location_city", "") or ""
            linkedin_url = getattr(config, "linkedin_profile_url", "") or ""
            github_url = getattr(config, "github_url", "") or ""

            # 1. Fill Primary Name Inputs
            self._fill_text_input(driver, ["#first_name", "input[name*='first_name' i]", "input[autocomplete='given-name']"], first_name)
            self._fill_text_input(driver, ["#last_name", "input[name*='last_name' i]", "input[autocomplete='family-name']"], last_name)
            self._fill_text_input(driver, ["#name", "input[name*='name' i]:not([name*='first']):not([name*='last'])"], full_name)

            # 2. Fill Contact Info
            self._fill_text_input(driver, ["#email", "input[type='email']", "input[name*='email' i]"], email)
            self._fill_text_input(driver, ["#phone", "input[type='tel']", "input[name*='phone' i]"], phone)

            # 3. Fill Location & Profile URLs
            if city:
                self._fill_text_input(driver, ["#job_application_location", "input[name*='location' i]"], city)
            if linkedin_url:
                self._fill_text_input(driver, ["input[name*='linkedin' i]", "input[autocomplete*='linkedin' i]"], linkedin_url)
            if github_url:
                self._fill_text_input(driver, ["input[name*='github' i]", "input[autocomplete*='github' i]"], github_url)

            # 4. Attach Resume File
            self._attach_resume(driver, config)

            # 5. Populate Custom Questions and Screening Fields
            self._answer_custom_questions(driver, qa_engine)

            # 6. Verify Pre-Submission Invariants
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

            # 7. Check Dry-Run Mode
            dry_run = bool(getattr(getattr(config, "runtime", None), "dry_run", False))
            if dry_run:
                logger.info("[DRY RUN] Greenhouse form filled and verified; skipping submit button.")
                return ATSApplicationResult(
                    success=True,
                    provider=self.name,
                    reason="dry_run_success",
                    dry_run=True,
                    details={"status": "verified"},
                )

            # 8. Submit Form
            submit_ok = self._click_submit(driver)
            return ATSApplicationResult(
                success=submit_ok,
                provider=self.name,
                reason="submitted" if submit_ok else "submit_click_failed",
                submitted=submit_ok,
            )

        except Exception as exc:
            logger.error(f"Greenhouse application filling failed: {exc}")
            return ATSApplicationResult(
                success=False,
                provider=self.name,
                reason=f"exception: {exc}",
                details={"error": str(exc)},
            )

    def validate_invariants(self, driver: Any) -> InvariantReport:
        """Verifies that required fields are filled, resume is attached, and no errors exist."""
        violations: list[str] = []
        missing_fields: list[str] = []
        unresolved_errors: list[str] = []

        try:
            # Check required fields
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

            # Check visible inline error messages
            error_elements = driver.find_elements(
                By.CSS_SELECTOR,
                ".field-error, .inline-error, [aria-invalid='true'], .error-message",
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

    def _fill_text_input(self, driver: Any, selectors: list[str], value: str) -> bool:
        """Finds and populates a text input matching one of the selectors."""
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
        """Finds the resume file input and attaches the candidate resume."""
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
            logger.debug(f"Resume upload failed: {exc}")
        return False

    def _answer_custom_questions(self, driver: Any, qa_engine: Any) -> None:
        """Finds custom question fields, resolves answers via AutoAnswer, and enters them."""
        if qa_engine is None:
            return

        try:
            # Custom text inputs and textareas
            fields = driver.find_elements(
                By.CSS_SELECTOR,
                ".field textarea, .field input[type='text'], div[id*='custom'] textarea, div[id*='custom'] input[type='text']",
            )
            for field_el in fields:
                if not field_el.is_displayed() or not field_el.is_enabled():
                    continue
                curr_val = field_el.get_attribute("value") or ""
                if curr_val.strip():
                    continue

                # Determine question label
                label_text = ""
                field_id = field_el.get_attribute("id")
                if field_id:
                    labels = driver.find_elements(By.CSS_SELECTOR, f"label[for='{field_id}']")
                    if labels and labels[0].is_displayed():
                        label_text = labels[0].text

                if not label_text:
                    label_text = field_el.get_attribute("placeholder") or field_el.get_attribute("aria-label") or ""

                if label_text:
                    ans = qa_engine.ans_question(label_text)
                    if ans:
                        field_el.send_keys(ans)

            # Custom dropdowns
            selects = driver.find_elements(By.CSS_SELECTOR, "select")
            for sel in selects:
                if not sel.is_displayed() or not sel.is_enabled():
                    continue
                label_text = ""
                sel_id = sel.get_attribute("id")
                if sel_id:
                    labels = driver.find_elements(By.CSS_SELECTOR, f"label[for='{sel_id}']")
                    if labels and labels[0].is_displayed():
                        label_text = labels[0].text

                if label_text:
                    ans = qa_engine.ans_question(label_text)
                    if ans:
                        options = sel.find_elements(By.TAG_NAME, "option")
                        for opt in options:
                            if ans.lower() in (opt.text or "").lower():
                                opt.click()
                                break
        except Exception as exc:
            logger.debug(f"Error answering Greenhouse custom questions: {exc}")

    def _click_submit(self, driver: Any) -> bool:
        """Finds and clicks the submit application button."""
        submit_selectors = [
            "#submit_app",
            "button[type='submit']",
            "input[type='submit']",
            "button[id*='submit' i]",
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
