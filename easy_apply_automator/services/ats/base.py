"""Base interfaces and protocols for external Applicant Tracking System (ATS) adapters."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class InvariantReport:
    """Encapsulates pre-submission invariant verification status for ATS forms."""

    valid: bool
    violations: list[str] = field(default_factory=list)
    missing_required_fields: list[str] = field(default_factory=list)
    unresolved_errors: list[str] = field(default_factory=list)


@dataclass(slots=True)
class ATSApplicationResult:
    """Result of an external ATS application attempt."""

    success: bool
    provider: str
    reason: str
    submitted: bool = False
    dry_run: bool = False
    details: dict[str, Any] = field(default_factory=dict)


class BaseATSAdapter(ABC):
    """Abstract base class for third-party ATS application form adapters."""

    name: str = "base"

    @abstractmethod
    def can_handle(self, url: str) -> bool:
        """Returns True if this adapter can process the given target URL."""
        raise NotImplementedError

    @abstractmethod
    def fill_application(
        self,
        driver: Any,
        job_metadata: Any,
        qa_engine: Any,
        config: Any,
    ) -> ATSApplicationResult:
        """Interacts with the ATS form, populates candidate details, and verifies invariants."""
        raise NotImplementedError

    @abstractmethod
    def validate_invariants(self, driver: Any) -> InvariantReport:
        """Verifies that all pre-submission safety criteria are satisfied."""
        raise NotImplementedError
