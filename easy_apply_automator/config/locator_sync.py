"""Remote locators registry, schema validator, and runtime hot-swapping service."""

from __future__ import annotations

import json
import logging
import os
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from selenium.webdriver.common.by import By

logger = logging.getLogger(__name__)

BY_MAP: dict[str, str] = {
    "css": By.CSS_SELECTOR,
    "xpath": By.XPATH,
    "id": By.ID,
    "class": By.CLASS_NAME,
    "name": By.NAME,
}


@dataclass(slots=True)
class LocatorDefinition:
    """Encapsulates a single element locator definition and its provenance."""

    key: str
    strategy: str
    selector: str
    source: str = "local"  # "local", "remote", or "self_healed"
    last_updated: str = field(default_factory=lambda: datetime.now().isoformat())

    @property
    def selenium_tuple(self) -> tuple[str, str]:
        by = BY_MAP.get(self.strategy.lower(), By.CSS_SELECTOR)
        return (by, self.selector)


class LocatorRegistryService:
    """Manages active DOM locators, remote manifest synchronization, and runtime hot-swapping."""

    def __init__(
        self,
        local_path: str | Path = "locators.yaml",
        remote_url: str = "",
        cache_path: str | Path = ".cache/locators.remote.yaml",
        auto_update: bool = False,
    ) -> None:
        self.local_path = Path(local_path)
        self.remote_url = remote_url or os.getenv("LOCATOR_MANIFEST_URL", "").strip()
        self.cache_path = Path(cache_path)
        self.auto_update = auto_update
        self._lock = threading.RLock()
        self._locators: dict[str, LocatorDefinition] = {}
        self.last_sync_status: dict[str, Any] = {
            "last_synced_at": None,
            "success": False,
            "source": "none",
            "remote_url": self.remote_url,
            "error": None,
        }

        # Initialize from local or cached manifest
        self.load_local()

    def load_local(self, path: str | Path | None = None) -> dict[str, tuple[str, str]]:
        """Loads and parses the local locators YAML file."""
        target = Path(path) if path else self.local_path
        with self._lock:
            if not target.exists():
                logger.debug(f"Locators file not found at {target}")
                return {}

            try:
                with target.open("r", encoding="utf-8") as stream:
                    raw = yaml.safe_load(stream) or {}

                if not self.validate_manifest(raw):
                    logger.warning(f"Locators file at {target} contains invalid schema.")
                    return {}

                self._locators.clear()
                for key, val in raw.items():
                    self._locators[key] = LocatorDefinition(
                        key=key,
                        strategy=str(val[0]).lower().strip(),
                        selector=str(val[1]).strip(),
                        source="local",
                    )
                self.last_sync_status["source"] = "local"
                self.last_sync_status["success"] = True
                self.last_sync_status["last_synced_at"] = datetime.now().isoformat()
            except Exception as exc:
                logger.error(f"Failed to load locators from {target}: {exc}")
                self.last_sync_status["error"] = str(exc)

            return {k: v.selenium_tuple for k, v in self._locators.items()}

    @staticmethod
    def validate_manifest(raw: Any) -> bool:
        """Validates that the raw manifest adheres to the required locator schema."""
        if not isinstance(raw, dict):
            return False
        if not raw:
            return False

        for key, val in raw.items():
            if not isinstance(key, str) or not key.strip():
                return False
            if not isinstance(val, (list, tuple)) or len(val) != 2:
                return False
            strategy, selector = val
            if not isinstance(strategy, str) or strategy.lower() not in BY_MAP:
                return False
            if not isinstance(selector, str) or not selector.strip():
                return False

        return True

    def sync_remote(
        self,
        remote_url: str | None = None,
        timeout_seconds: float = 8.0,
    ) -> bool:
        raw_url = remote_url or self.remote_url or os.getenv("LOCATOR_MANIFEST_URL") or ""
        url = raw_url.strip()
        if not url:
            return False

        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "EasyApply-Automator-LocatorSync/1.0",
                "Accept": "application/x-yaml, application/yaml, application/json, text/plain",
            },
        )

        try:
            with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
                content = resp.read().decode("utf-8")

            try:
                data = yaml.safe_load(content)
            except Exception:
                data = json.loads(content)

            if not self.validate_manifest(data):
                logger.warning(f"Remote locator manifest from '{url}' failed schema validation.")
                with self._lock:
                    self.last_sync_status.update({
                        "last_synced_at": datetime.now().isoformat(),
                        "success": False,
                        "remote_url": url,
                        "error": "schema_validation_failed",
                    })
                return False

            with self._lock:
                for key, val in data.items():
                    self._locators[key] = LocatorDefinition(
                        key=key,
                        strategy=str(val[0]).lower().strip(),
                        selector=str(val[1]).strip(),
                        source="remote",
                        last_updated=datetime.now().isoformat(),
                    )

                # Atomically cache remote manifest
                try:
                    self.cache_path.parent.mkdir(parents=True, exist_ok=True)
                    self.cache_path.write_text(content, encoding="utf-8")
                except Exception as cache_exc:
                    logger.debug(f"Failed to cache remote locators: {cache_exc}")

                # Update local file if auto_update is active
                if self.auto_update:
                    try:
                        self.local_path.write_text(content, encoding="utf-8")
                    except Exception as local_exc:
                        logger.debug(f"Failed to persist auto_update locators: {local_exc}")

                self.last_sync_status.update({
                    "last_synced_at": datetime.now().isoformat(),
                    "success": True,
                    "source": "remote",
                    "remote_url": url,
                    "error": None,
                })
                logger.info(f"Successfully synced {len(data)} locators from remote '{url}'")
                return True

        except Exception as exc:
            logger.warning(f"Remote locator sync failed from '{url}': {exc}")
            with self._lock:
                self.last_sync_status.update({
                    "last_synced_at": datetime.now().isoformat(),
                    "success": False,
                    "remote_url": url,
                    "error": str(exc),
                })
            return False

    def update_locator(
        self,
        key: str,
        strategy: str,
        selector: str,
        source: str = "self_healed",
    ) -> bool:
        """Dynamically hot-swaps or updates a single locator in memory."""
        k = (key or "").strip()
        strat = (strategy or "").lower().strip()
        sel = (selector or "").strip()

        if not k or strat not in BY_MAP or not sel:
            return False

        with self._lock:
            self._locators[k] = LocatorDefinition(
                key=k,
                strategy=strat,
                selector=sel,
                source=source,
                last_updated=datetime.now().isoformat(),
            )
            logger.info(f"Locator '{k}' hot-swapped ({source}): [{strat}, '{sel}']")
            return True

    def get_locator(self, key: str) -> tuple[str, str] | None:
        """Returns the raw (strategy, selector) tuple for a given key, or None."""
        with self._lock:
            loc = self._locators.get(key)
            return (loc.strategy, loc.selector) if loc else None

    def get_selenium_locator(self, key: str) -> tuple[str, str] | None:
        """Returns the (By, selector) tuple for a given key, or None."""
        with self._lock:
            loc = self._locators.get(key)
            return loc.selenium_tuple if loc else None

    def get_selenium_locators(self) -> dict[str, tuple[str, str]]:
        """Returns all locators mapped to Selenium By tuples."""
        with self._lock:
            return {k: v.selenium_tuple for k, v in self._locators.items()}

    def export_raw(self) -> dict[str, list[str]]:
        """Exports raw locator dictionary in [strategy, selector] format."""
        with self._lock:
            return {k: [v.strategy, v.selector] for k, v in self._locators.items()}

    def export_summary(self) -> dict[str, Any]:
        """Returns active locator statistics, provenance counts, and sync status."""
        with self._lock:
            counts: dict[str, int] = {}
            for loc in self._locators.values():
                counts[loc.source] = counts.get(loc.source, 0) + 1

            return {
                "total_locators": len(self._locators),
                "source_breakdown": counts,
                "sync_status": dict(self.last_sync_status),
                "locators": {
                    k: {
                        "strategy": v.strategy,
                        "selector": v.selector,
                        "source": v.source,
                        "last_updated": v.last_updated,
                    }
                    for k, v in self._locators.items()
                },
            }
