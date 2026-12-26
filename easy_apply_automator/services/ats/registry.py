"""Central registry and execution dispatcher for external Applicant Tracking Systems."""

from __future__ import annotations

import logging
from typing import Any

from .base import ATSApplicationResult, BaseATSAdapter
from .greenhouse import GreenhouseAdapter
from .lever import LeverAdapter

logger = logging.getLogger(__name__)


class ATSRegistry:
    """Manages registered ATS adapters and coordinates external form completion."""

    def __init__(self, adapters: list[BaseATSAdapter] | None = None) -> None:
        self.adapters: list[BaseATSAdapter] = (
            adapters
            if adapters is not None
            else [
                GreenhouseAdapter(),
                LeverAdapter(),
            ]
        )

    def register(self, adapter: BaseATSAdapter) -> None:
        """Adds a new ATS adapter to the registry."""
        self.adapters.append(adapter)

    def get_adapter(
        self, url: str, allowed_providers: list[str] | None = None
    ) -> BaseATSAdapter | None:
        """Finds the first matching ATS adapter for the given URL."""
        if not url:
            return None

        clean_url = url.lower()
        allowed = [p.lower() for p in (allowed_providers or [])] if allowed_providers else None

        for adapter in self.adapters:
            if allowed is not None and adapter.name.lower() not in allowed:
                continue
            if adapter.can_handle(clean_url):
                return adapter

        return None

    def execute_ats_flow(
        self,
        driver: Any,
        job_metadata: Any,
        qa_engine: Any,
        config: Any,
    ) -> ATSApplicationResult:
        """Coordinates finding the right adapter and executing external application flow."""
        current_url = ""
        try:
            current_url = driver.current_url or ""
        except Exception:
            pass

        allowed = getattr(config, "allowed_ats_providers", None)
        adapter = self.get_adapter(current_url, allowed_providers=allowed)

        if not adapter:
            logger.info(f"No matching ATS adapter found for URL: {current_url}")
            return ATSApplicationResult(
                success=False,
                provider="unknown",
                reason="unsupported_ats_provider",
                details={"url": current_url},
            )

        logger.info(f"Executing ATS automation flow with '{adapter.name}' for URL: {current_url}")
        return adapter.fill_application(driver, job_metadata, qa_engine, config)
