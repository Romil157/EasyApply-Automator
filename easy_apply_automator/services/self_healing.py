"""Self-healing DOM diagnostic engine for repairing broken element selectors in real time."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from selenium.webdriver.common.by import By

logger = logging.getLogger(__name__)

# Disallowed negative actions that must NEVER be targeted by self-healing
DISALLOWED_PATTERNS: tuple[str, ...] = (
    "dismiss",
    "close",
    "cancel",
    "discard",
    "delete",
    "remove",
    "artdeco-modal__dismiss",
    "close-small",
    "close-medium",
    "modal-close",
)

# Built-in semantic repair heuristics for common LinkedIn UI variants
HEURISTIC_REPAIR_CANDIDATES: dict[str, list[tuple[str, str]]] = {
    "submit": [
        ("css", "button[aria-label*='Submit application' i]"),
        ("css", "button[aria-label*='Submit' i]:not([aria-label*='Cancel' i])"),
        ("css", "div.jobs-easy-apply-modal footer button.artdeco-button--primary"),
        ("css", "footer button.artdeco-button--primary"),
        ("css", "button[data-easy-apply-next-button]"),
        ("xpath", "//button[contains(translate(normalize-space(.), 'SUBMIT', 'submit'), 'submit') and not(contains(., 'Cancel'))]"),
    ],
    "next": [
        ("css", "button[aria-label*='Continue to next step' i]"),
        ("css", "button[aria-label*='Next' i]"),
        ("css", "button[aria-label*='Continue' i]"),
        ("css", "div.jobs-easy-apply-modal footer button.artdeco-button--primary"),
        ("css", "footer button.artdeco-button--primary"),
        ("xpath", "//button[contains(translate(normalize-space(.), 'NEXT', 'next'), 'next')]"),
    ],
    "review": [
        ("css", "button[aria-label*='Review your application' i]"),
        ("css", "button[aria-label*='Review' i]"),
        ("css", "div.jobs-easy-apply-modal footer button.artdeco-button--primary"),
        ("css", "footer button.artdeco-button--primary"),
        ("xpath", "//button[contains(translate(normalize-space(.), 'REVIEW', 'review'), 'review')]"),
    ],
    "follow": [
        ("css", "div[role='checkbox'][aria-label*='Follow ' i]"),
        ("css", "div[role='checkbox'][aria-label*='follow' i]"),
        ("css", "label[for='follow-company-checkbox']"),
        ("css", "label[for*='follow']"),
        ("xpath", "//div[@role='checkbox' and contains(translate(@aria-label, 'FOLLOW', 'follow'), 'follow')]"),
    ],
    "follow_checkbox": [
        ("css", "input#follow-company-checkbox"),
        ("css", "div[role='checkbox'][aria-label*='Follow ' i]"),
        ("css", "div[role='checkbox'][aria-label*='follow' i]"),
        ("xpath", "//input[contains(@id, 'follow')]"),
    ],
    "easy_apply_button": [
        ("css", "button.jobs-apply-button"),
        ("css", "button[aria-label*='Easy Apply' i]"),
        ("css", "div.jobs-apply-button--top-card button"),
        ("xpath", "//button[contains(normalize-space(.), 'Easy Apply')]"),
    ],
    "upload_resume": [
        ("css", "input[type='file'][id*='resume' i]"),
        ("css", "input[type='file']"),
        ("xpath", "//*[contains(@id, 'jobs-document-upload-file-input-upload-resume')]"),
    ],
}

SEMANTIC_GOAL_DESCRIPTIONS: dict[str, str] = {
    "submit": "Submit the completed job application form",
    "next": "Continue to the next step of the application wizard",
    "review": "Review entered information before submitting application",
    "follow": "Follow company checkbox/toggle control",
    "follow_checkbox": "Follow company input checkbox",
    "easy_apply_button": "Open the Easy Apply application flow from job details view",
    "upload_resume": "Resume file upload input element",
}


class SelfHealingEngine:
    """Diagnoses failed selectors, evaluates candidate DOM elements, and hot-fixes locator mappings."""

    def __init__(self, log: Any = None) -> None:
        self.log = log

    @staticmethod
    def is_safe_element(element: Any, target_key: str) -> bool:
        """Verifies that the element is not a dismiss/cancel button or invalid control."""
        try:
            aria_label = (element.get_attribute("aria-label") or "").lower()
            text = (element.text or "").lower()
            classes = (element.get_attribute("class") or "").lower()
            el_id = (element.get_attribute("id") or "").lower()

            # Strictly reject dismiss/cancel buttons
            for disallowed in DISALLOWED_PATTERNS:
                if disallowed in aria_label or disallowed in text or disallowed in classes or disallowed in el_id:
                    return False

            # Semantic confirmation for critical actions
            if target_key in ("submit", "next", "review"):
                tag = (element.tag_name or "").lower()
                role = (element.get_attribute("role") or "").lower()
                if tag not in ("button", "a", "input", "div") and role not in ("button", "link"):
                    return False

            return bool(element.is_displayed() and element.is_enabled())
        except Exception:
            return False

    def extract_interactive_candidates(
        self, driver: Any, root: Any = None, max_candidates: int = 20
    ) -> list[dict[str, Any]]:
        """Extracts candidate interactive elements from the current container or page."""
        candidates: list[dict[str, Any]] = []
        context = root or driver

        try:
            elements = context.find_elements(
                By.CSS_SELECTOR,
                "button, div[role='button'], div[role='checkbox'], input[type='submit'], input[type='button'], input[type='file'], a[role='button']",
            )

            for el in elements:
                try:
                    if not el.is_displayed():
                        continue
                    tag = (el.tag_name or "").lower()
                    el_id = el.get_attribute("id") or ""
                    classes = el.get_attribute("class") or ""
                    aria_label = el.get_attribute("aria-label") or ""
                    name = el.get_attribute("name") or ""
                    role = el.get_attribute("role") or ""
                    txt = (el.text or "").strip()[:80]

                    candidates.append({
                        "tag": tag,
                        "id": el_id,
                        "class": classes,
                        "name": name,
                        "role": role,
                        "aria_label": aria_label,
                        "text": txt,
                    })
                    if len(candidates) >= max_candidates:
                        break
                except Exception:
                    continue
        except Exception as exc:
            logger.debug(f"Error extracting interactive candidates: {exc}")

        return candidates

    def heal_with_heuristics(
        self, driver: Any, target_key: str, root: Any = None
    ) -> tuple[Any, tuple[str, str]] | None:
        """Tests ranked fallback selectors against the live DOM."""
        candidates = HEURISTIC_REPAIR_CANDIDATES.get(target_key, [])
        context = root or driver

        for strat, sel in candidates:
            try:
                by = By.XPATH if strat.lower() == "xpath" else By.CSS_SELECTOR
                elements = context.find_elements(by, sel)
                for el in elements:
                    if self.is_safe_element(el, target_key):
                        logger.info(f"Self-healed '{target_key}' via heuristic [{strat}, '{sel}']")
                        return (el, (strat, sel))
            except Exception:
                continue

        return None

    def heal_with_llm(
        self,
        driver: Any,
        target_key: str,
        original_selector: tuple[str, str] | None,
        llm_client: Any,
        root: Any = None,
    ) -> tuple[Any, tuple[str, str]] | None:
        """Prompts LLMClient to diagnose and propose repaired selector based on DOM candidates."""
        if llm_client is None or not getattr(llm_client, "is_available", lambda: False)():
            return None

        candidates = self.extract_interactive_candidates(driver, root=root, max_candidates=15)
        if not candidates:
            return None

        goal = SEMANTIC_GOAL_DESCRIPTIONS.get(target_key, f"Action control for {target_key}")
        orig_desc = f"{original_selector[0]} -> {original_selector[1]}" if original_selector else "none"

        prompt = (
            f"You are a web automation diagnostic agent repairing a broken Selenium selector on LinkedIn.\n"
            f"Target action: '{target_key}'\n"
            f"Semantic goal: {goal}\n"
            f"Broken original selector: {orig_desc}\n\n"
            f"Interactive elements currently visible on the page:\n"
            f"{json.dumps(candidates, indent=2)}\n\n"
            f"Rules:\n"
            f"1. Select the single element that best fulfills the semantic goal.\n"
            f"2. Never select close, dismiss, or cancel buttons.\n"
            f"3. Return valid JSON only with format:\n"
            f'{{"strategy": "css"|"xpath", "selector": "<selector_string>"}}\n'
            f"If no matching element is found, return {{\"strategy\": \"none\", \"selector\": \"none\"}}."
        )

        try:
            response = llm_client.query(
                prompt,
                system_prompt="You are an expert browser automation selector diagnostic agent. Output valid JSON only.",
                timeout_seconds=10.0,
            )
            if not response:
                return None

            clean_resp = re.sub(r"^```(?:json)?\s*", "", response.strip())
            clean_resp = re.sub(r"\s*```$", "", clean_resp).strip()
            data = json.loads(clean_resp)
            strat = str(data.get("strategy", "")).lower().strip()
            sel = str(data.get("selector", "")).strip()

            if strat in ("css", "xpath") and sel and sel.lower() != "none":
                by = By.XPATH if strat == "xpath" else By.CSS_SELECTOR
                context = root or driver
                elements = context.find_elements(by, sel)
                for el in elements:
                    if self.is_safe_element(el, target_key):
                        logger.info(f"Self-healed '{target_key}' via LLM [{strat}, '{sel}']")
                        return (el, (strat, sel))
        except Exception as exc:
            logger.debug(f"LLM selector healing failed for '{target_key}': {exc}")

        return None

    def attempt_heal(
        self,
        driver: Any,
        target_key: str,
        original_selector: tuple[str, str] | None = None,
        llm_client: Any = None,
        root: Any = None,
    ) -> tuple[Any, tuple[str, str]] | None:
        """Coordinates the self-healing cascade (Heuristics -> LLM fallback)."""
        # 1. Fast deterministic heuristic check (0ms overhead)
        healed = self.heal_with_heuristics(driver, target_key, root=root)
        if healed is not None:
            return healed

        # 2. LLM fallback check
        if llm_client is not None:
            return self.heal_with_llm(
                driver,
                target_key,
                original_selector=original_selector,
                llm_client=llm_client,
                root=root,
            )

        return None
