"""Unit and integration tests for remote locators hot-swapping and self-healing DOM diagnostics.

Verifies:
1. LocatorRegistryService local loading, schema validation, and hot-swapping.
2. Remote manifest synchronization, atomic caching, and offline fallback.
3. SelfHealingEngine heuristic repair candidates, safety barriers, and LLM-assisted repair.
4. DiagnosticsService self-healing integration and telemetry emission.
5. SubmitFlowMixin action button dynamic recovery via self-healing.
6. Dashboard REST API endpoints for locator management.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from selenium.webdriver.common.by import By

from easy_apply_automator.config.locator_sync import LocatorRegistryService
from easy_apply_automator.dashboard.server import create_dashboard_app
from easy_apply_automator.services.diagnostics_service import DiagnosticsService
from easy_apply_automator.services.self_healing import (
    DISALLOWED_PATTERNS,
    SelfHealingEngine,
)


def _create_mock_element(
    tag_name: str = "button",
    text: str = "",
    attrs: dict[str, str] | None = None,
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
    return el


class TestLocatorRegistryService:
    def test_load_local_success(self, tmp_path: Path) -> None:
        loc_file = tmp_path / "locators.yaml"
        loc_file.write_text(
            "submit: ['css', 'button.submit-app']\nnext: ['xpath', '//button[@id=\"next\"]']\n",
            encoding="utf-8",
        )
        registry = LocatorRegistryService(local_path=loc_file)
        assert len(registry._locators) == 2
        assert registry.get_locator("submit") == ("css", "button.submit-app")
        assert registry.get_selenium_locator("submit") == (By.CSS_SELECTOR, "button.submit-app")
        assert registry.get_selenium_locator("next") == (By.XPATH, '//button[@id="next"]')

    def test_validate_manifest(self) -> None:
        assert LocatorRegistryService.validate_manifest({"submit": ["css", "button.sub"]}) is True
        assert LocatorRegistryService.validate_manifest({"next": ["xpath", "//button"]}) is True

        # Invalid cases
        assert LocatorRegistryService.validate_manifest([]) is False
        assert LocatorRegistryService.validate_manifest({}) is False
        assert LocatorRegistryService.validate_manifest({"submit": ["invalid_strat", "btn"]}) is False
        assert LocatorRegistryService.validate_manifest({"submit": ["css"]}) is False
        assert LocatorRegistryService.validate_manifest({"submit": ["css", ""]}) is False

    def test_update_locator_hot_swap(self, tmp_path: Path) -> None:
        loc_file = tmp_path / "locators.yaml"
        loc_file.write_text("submit: ['css', 'button.old']\n", encoding="utf-8")
        registry = LocatorRegistryService(local_path=loc_file)

        assert registry.get_locator("submit") == ("css", "button.old")

        # Hot-swap
        ok = registry.update_locator("submit", "css", "button.healed", source="self_healed")
        assert ok is True
        assert registry.get_locator("submit") == ("css", "button.healed")
        assert registry.get_selenium_locator("submit") == (By.CSS_SELECTOR, "button.healed")
        assert registry._locators["submit"].source == "self_healed"

    def test_sync_remote_success(self, tmp_path: Path) -> None:
        loc_file = tmp_path / "locators.yaml"
        loc_file.write_text("submit: ['css', 'button.old']\n", encoding="utf-8")
        cache_file = tmp_path / "cache.yaml"

        remote_yaml = "submit: ['css', 'button.remote']\nnext: ['css', 'button.next_remote']\n"

        registry = LocatorRegistryService(
            local_path=loc_file,
            remote_url="https://raw.githubusercontent.com/test/locators.yaml",
            cache_path=cache_file,
        )

        mock_resp = MagicMock()
        mock_resp.read.return_value = remote_yaml.encode("utf-8")
        mock_resp.__enter__.return_value = mock_resp

        with patch("urllib.request.urlopen", return_value=mock_resp):
            ok = registry.sync_remote()
            assert ok is True
            assert registry.get_locator("submit") == ("css", "button.remote")
            assert registry.get_locator("next") == ("css", "button.next_remote")
            assert cache_file.exists()
            assert registry.last_sync_status["success"] is True

    def test_sync_remote_invalid_schema_preserves_local(self, tmp_path: Path) -> None:
        loc_file = tmp_path / "locators.yaml"
        loc_file.write_text("submit: ['css', 'button.old']\n", encoding="utf-8")

        registry = LocatorRegistryService(
            local_path=loc_file,
            remote_url="https://example.com/locators.yaml",
        )

        mock_resp = MagicMock()
        mock_resp.read.return_value = b"invalid: ['bad_strategy', '']\n"
        mock_resp.__enter__.return_value = mock_resp

        with patch("urllib.request.urlopen", return_value=mock_resp):
            ok = registry.sync_remote()
            assert ok is False
            assert registry.get_locator("submit") == ("css", "button.old")

    def test_sync_remote_network_error_fallback(self, tmp_path: Path) -> None:
        loc_file = tmp_path / "locators.yaml"
        loc_file.write_text("submit: ['css', 'button.old']\n", encoding="utf-8")

        registry = LocatorRegistryService(
            local_path=loc_file,
            remote_url="https://example.com/locators.yaml",
        )

        with patch("urllib.request.urlopen", side_effect=Exception("Connection refused")):
            ok = registry.sync_remote()
            assert ok is False
            assert registry.get_locator("submit") == ("css", "button.old")
            assert "Connection refused" in str(registry.last_sync_status["error"])

    def test_export_summary(self, tmp_path: Path) -> None:
        loc_file = tmp_path / "locators.yaml"
        loc_file.write_text("submit: ['css', 'button.sub']\n", encoding="utf-8")
        registry = LocatorRegistryService(local_path=loc_file)
        registry.update_locator("next", "css", "button.nxt", source="self_healed")

        summary = registry.export_summary()
        assert summary["total_locators"] == 2
        assert summary["source_breakdown"]["local"] == 1
        assert summary["source_breakdown"]["self_healed"] == 1


class TestSelfHealingEngine:
    def test_is_safe_element_accepts_valid(self) -> None:
        btn = _create_mock_element(
            tag_name="button",
            text="Submit application",
            attrs={"aria-label": "Submit application", "role": "button"},
            displayed=True,
            enabled=True,
        )
        assert SelfHealingEngine.is_safe_element(btn, "submit") is True

    def test_is_safe_element_rejects_dismiss_and_cancel(self) -> None:
        for disallowed in DISALLOWED_PATTERNS[:4]:
            btn = _create_mock_element(
                tag_name="button",
                text=disallowed,
                attrs={"aria-label": f"Click to {disallowed}"},
                displayed=True,
                enabled=True,
            )
            assert SelfHealingEngine.is_safe_element(btn, "submit") is False

    def test_extract_interactive_candidates(self) -> None:
        engine = SelfHealingEngine()
        driver = MagicMock()

        btn1 = _create_mock_element(tag_name="button", text="Next", attrs={"aria-label": "Continue"})
        btn2 = _create_mock_element(tag_name="button", text="Cancel", attrs={"aria-label": "Dismiss"})
        driver.find_elements.return_value = [btn1, btn2]

        candidates = engine.extract_interactive_candidates(driver)
        assert len(candidates) == 2
        assert candidates[0]["text"] == "Next"
        assert candidates[0]["aria_label"] == "Continue"

    def test_heal_with_heuristics_submit(self) -> None:
        engine = SelfHealingEngine()
        driver = MagicMock()

        submit_btn = _create_mock_element(
            tag_name="button",
            text="Submit application",
            attrs={"aria-label": "Submit application", "class": "artdeco-button--primary"},
            displayed=True,
            enabled=True,
        )

        def find_elements(by: Any, sel: str) -> list[MagicMock]:
            if "Submit application" in sel:
                return [submit_btn]
            return []

        driver.find_elements.side_effect = find_elements

        result = engine.heal_with_heuristics(driver, "submit")
        assert result is not None
        el, (strat, sel) = result
        assert el is submit_btn
        assert "submit" in sel.lower()

    def test_heal_with_heuristics_next(self) -> None:
        engine = SelfHealingEngine()
        driver = MagicMock()

        next_btn = _create_mock_element(
            tag_name="button",
            text="Continue",
            attrs={"aria-label": "Continue to next step"},
            displayed=True,
            enabled=True,
        )

        def find_elements(by: Any, sel: str) -> list[MagicMock]:
            if "Continue to next step" in sel:
                return [next_btn]
            return []

        driver.find_elements.side_effect = find_elements

        result = engine.heal_with_heuristics(driver, "next")
        assert result is not None
        el, (strat, sel) = result
        assert el is next_btn

    def test_heal_with_heuristics_follow(self) -> None:
        engine = SelfHealingEngine()
        driver = MagicMock()

        follow_div = _create_mock_element(
            tag_name="div",
            text="Follow TIC",
            attrs={"role": "checkbox", "aria-label": "Follow The Information Company"},
            displayed=True,
            enabled=True,
        )

        def find_elements(by: Any, sel: str) -> list[MagicMock]:
            if "Follow " in sel:
                return [follow_div]
            return []

        driver.find_elements.side_effect = find_elements

        result = engine.heal_with_heuristics(driver, "follow")
        assert result is not None
        el, (strat, sel) = result
        assert el is follow_div

    def test_heal_with_llm(self) -> None:
        engine = SelfHealingEngine()
        driver = MagicMock()

        healed_btn = _create_mock_element(
            tag_name="button",
            text="Send App",
            attrs={"id": "custom-send-btn"},
            displayed=True,
            enabled=True,
        )

        def find_elements(by: Any, sel: str) -> list[MagicMock]:
            if "#custom-send-btn" in sel:
                return [healed_btn]
            if "button" in sel:
                return [healed_btn]
            return []

        driver.find_elements.side_effect = find_elements

        llm = MagicMock()
        llm.is_available.return_value = True
        llm.query.return_value = json.dumps({"strategy": "css", "selector": "#custom-send-btn"})

        result = engine.heal_with_llm(
            driver, "submit", original_selector=("css", "button.submit"), llm_client=llm
        )
        assert result is not None
        el, (strat, sel) = result
        assert el is healed_btn
        assert sel == "#custom-send-btn"

    def test_attempt_heal_prefers_heuristics(self) -> None:
        engine = SelfHealingEngine()
        driver = MagicMock()

        submit_btn = _create_mock_element(
            tag_name="button",
            text="Submit application",
            attrs={"aria-label": "Submit application"},
            displayed=True,
            enabled=True,
        )
        driver.find_elements.return_value = [submit_btn]

        llm = MagicMock()
        llm.is_available.return_value = True

        result = engine.attempt_heal(driver, "submit", llm_client=llm)
        assert result is not None
        llm.query.assert_not_called()  # Fast heuristic succeeded; zero LLM calls


class TestDiagnosticsServiceIntegration:
    def test_attempt_self_heal_updates_bot_locator_and_emits_event(self) -> None:
        bot = MagicMock()
        bot.config.self_healing_enabled = True
        bot.locator = {"submit": (By.CSS_SELECTOR, "button.old")}
        bot.locator_registry = MagicMock()

        diag = DiagnosticsService(bot)
        driver = MagicMock()

        healed_btn = _create_mock_element(
            tag_name="button",
            text="Submit application",
            attrs={"aria-label": "Submit application"},
            displayed=True,
            enabled=True,
        )
        driver.find_elements.return_value = [healed_btn]

        elements = diag.attempt_self_heal(driver, "submit")
        assert len(elements) == 1
        assert elements[0] is healed_btn

        # Verify registry was updated
        bot.locator_registry.update_locator.assert_called_once()
        # Verify telemetry was logged
        bot.log_event.assert_any_call(
            "selector_self_healed",
            element_type="submit",
            original_selector=(By.CSS_SELECTOR, "button.old"),
            healed_strategy="css",
            healed_selector="button[aria-label*='Submit application' i]",
        )

    def test_self_healing_disabled(self) -> None:
        bot = MagicMock()
        bot.config.self_healing_enabled = False
        diag = DiagnosticsService(bot)
        driver = MagicMock()

        elements = diag.attempt_self_heal(driver, "submit")
        assert elements == []


class TestSubmitFlowSelfHealing:
    def test_find_action_button_self_heals(self) -> None:
        from easy_apply_automator.services._submit_flow import SubmitFlowMixin

        mixin: Any = SubmitFlowMixin()
        bot = MagicMock()
        bot.config.self_healing_enabled = True
        bot.locator = {"submit": (By.CSS_SELECTOR, "button.old")}

        # Primary finder returns None
        bot._find_clickable.return_value = None

        healed_btn = _create_mock_element(
            tag_name="button",
            text="Submit application",
            attrs={"aria-label": "Submit application"},
            displayed=True,
            enabled=True,
        )
        bot.diagnostics.attempt_self_heal.return_value = [healed_btn]
        mixin.bot = bot

        found = mixin._find_action_button("submit", allow_self_healing=True)
        assert found is healed_btn
        bot.diagnostics.attempt_self_heal.assert_called_with(bot.browser, "submit", root=None)


class TestDashboardLocatorEndpoints:
    @pytest.fixture
    def client(self, tmp_path: Path):
        loc_file = tmp_path / "locators.yaml"
        loc_file.write_text("submit: ['css', 'button.sub']\n", encoding="utf-8")
        app = create_dashboard_app(
            config_path=str(tmp_path / "config.yaml"),
            qa_path=str(tmp_path / "qa.yaml"),
            results_dir=str(tmp_path / "results"),
        )
        app.config["TESTING"] = True
        return app.test_client()

    def test_get_locators(self, client) -> None:
        resp = client.get("/api/locators")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["success"] is True
        assert "data" in data

    def test_reload_locators(self, client) -> None:
        resp = client.post("/api/locators/reload")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["success"] is True

    def test_update_locator(self, client) -> None:
        resp = client.post(
            "/api/locators/update",
            json={"key": "submit", "strategy": "css", "selector": "button.new"},
        )
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["success"] is True
        assert data["key"] == "submit"
