"""Clean domain models and data container classes representing configurations and run status."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(slots=True)
class SessionMetrics:
    """Holds job counts and status metrics for the current execution session."""

    jobs_processed: int = 0
    jobs_submitted: int = 0
    jobs_attempted: int = 0
    jobs_failed_attempts: int = 0
    jobs_failed_medical: int = 0


@dataclass(slots=True)
class RuntimeConfig:
    """Holds operational constraints like durations, thresholds, and break timing limits."""

    max_pages_per_search: int = 3
    session_duration_hours_min: float = 3.0
    session_duration_hours_max: float = 5.0
    short_break_min_seconds: int = 20
    short_break_max_seconds: int = 75
    short_break_every_min_minutes: int = 8
    short_break_every_max_minutes: int = 18
    throughput_window_minutes: int = 30
    shuffle_search_combos: bool = False
    max_apply_seconds: int = 20
    max_applications: int = 0
    dry_run: bool = False
    headless: bool = False
    user_data_dir: str = ""
    proxy: str = ""
    performance_mode: bool = True
    fast_qa_cache: bool = True
    batch_dom_extraction: bool = True
    skip_non_easy_apply_cards: bool = True
    streamlined_waits: bool = True


@dataclass(slots=True)
class PerformanceModeConfig:
    """Configures high-throughput execution flags and optimizations."""

    enabled: bool = True
    fast_qa_cache: bool = True
    batch_dom_extraction: bool = True
    skip_non_easy_apply_cards: bool = True
    streamlined_waits: bool = True


@dataclass(slots=True)
class AppConfig:
    """Holds user profile preferences, login credentials, blacklist keywords, and file targets."""

    username: str = ""
    password: str = ""
    phone_number: str = ""
    salary: str = ""
    rate: str = ""
    positions: list[str] = field(default_factory=list)
    locations: list[str] = field(default_factory=list)
    uploads: dict[str, str] = field(default_factory=dict)
    location_country: str = "IN"
    location_city: str = "Mumbai"
    linkedin_profile_url: str = ""
    # High-sensitivity PII used to auto-fill Easy Apply forms. Sourced from env
    # vars (see .env.example) — never persisted inside the repo.
    full_name: str = ""
    first_name: str = ""
    last_name: str = ""
    form_email: str = ""
    github_url: str = ""
    blacklist: list[str] = field(default_factory=list)
    blacklist_titles: list[str] = field(default_factory=list)
    filters: dict[str, list[str]] = field(default_factory=dict)
    locators: dict[str, list[str]] = field(default_factory=dict)
    experience_level: list[int] = field(default_factory=list)
    date_posted: str = ""
    workplace_types: list[str] = field(default_factory=list)
    job_types: list[str] = field(default_factory=list)
    ans_yaml_path: str = "questions_answers.yaml"
    results_filename: str = "results.json"
    events_filename: str = "logs/events.jsonl"
    cookies_path: str = ".auth/linkedin_cookies.json"
    profile_id: str = "default"
    enable_external_ats: bool = False
    allowed_ats_providers: list[str] = field(default_factory=lambda: ["greenhouse", "lever"])
    remote_locators_url: str = ""
    auto_update_locators: bool = False
    self_healing_enabled: bool = True
    follow_company: bool = False
    follow_company_required: bool = False
    performance_mode: PerformanceModeConfig = field(default_factory=PerformanceModeConfig)
    runtime: RuntimeConfig = field(default_factory=RuntimeConfig)

    @classmethod
    def from_dict(cls, parameters: dict[str, Any], results_filename: str) -> AppConfig:
        uploads = parameters.get("uploads") or {}
        if not isinstance(uploads, dict):
            uploads = {}

        def _to_bool(val: Any, default: bool = False) -> bool:
            if val is None:
                return default
            if isinstance(val, bool):
                return val
            return str(val).strip().lower() in ("true", "1", "yes", "y")

        perf_cfg = parameters.get("performance_mode", {})
        if isinstance(perf_cfg, dict):
            perf_enabled = _to_bool(perf_cfg.get("enabled", True), default=True)
            fast_qa = _to_bool(perf_cfg.get("fast_qa_cache", True), default=True)
            batch_dom = _to_bool(perf_cfg.get("batch_dom_extraction", True), default=True)
            skip_non_ea = _to_bool(perf_cfg.get("skip_non_easy_apply_cards", True), default=True)
            streamlined_w = _to_bool(perf_cfg.get("streamlined_waits", True), default=True)
        else:
            perf_enabled = _to_bool(perf_cfg, default=True)
            fast_qa = perf_enabled
            batch_dom = perf_enabled
            skip_non_ea = perf_enabled
            streamlined_w = perf_enabled

        runtime = RuntimeConfig(
            max_pages_per_search=int(parameters.get("max_pages_per_search", 3)),
            session_duration_hours_min=float(parameters.get("session_duration_hours_min", 3.0)),
            session_duration_hours_max=float(parameters.get("session_duration_hours_max", 5.0)),
            short_break_min_seconds=int(parameters.get("short_break_min_seconds", 20)),
            short_break_max_seconds=int(parameters.get("short_break_max_seconds", 75)),
            short_break_every_min_minutes=int(parameters.get("short_break_every_min_minutes", 8)),
            short_break_every_max_minutes=int(parameters.get("short_break_every_max_minutes", 18)),
            throughput_window_minutes=int(parameters.get("throughput_window_minutes", 30)),
            shuffle_search_combos=_to_bool(parameters.get("shuffle_search_combos", False)),
            max_apply_seconds=int(parameters.get("max_apply_seconds", 20)),
            max_applications=int(parameters.get("max_applications", 0)),
            dry_run=_to_bool(parameters.get("dry_run", False)),
            headless=_to_bool(parameters.get("headless", False)),
            user_data_dir=str(parameters.get("user_data_dir", "")).strip(),
            proxy=str(parameters.get("proxy", "")).strip(),
            performance_mode=perf_enabled,
            fast_qa_cache=fast_qa,
            batch_dom_extraction=batch_dom,
            skip_non_easy_apply_cards=skip_non_ea,
            streamlined_waits=streamlined_w,
        )


        experience_level = []
        for v in parameters.get("experience_level", []):
            if v is not None:
                experience_level.append(int(v))

        workplace_types = [str(w) for w in parameters.get("workplace_types", []) if w]
        job_types = [str(j) for j in parameters.get("job_types", []) if j]

        perf_mode = PerformanceModeConfig(
            enabled=perf_enabled,
            fast_qa_cache=fast_qa,
            batch_dom_extraction=batch_dom,
            skip_non_easy_apply_cards=skip_non_ea,
            streamlined_waits=streamlined_w,
        )

        return cls(
            username=str(parameters.get("username", "")),
            password=str(parameters.get("password", "")),
            phone_number=str(parameters.get("phone_number", "")),
            salary=str(parameters.get("salary", "")),
            rate=str(parameters.get("rate", "")),
            positions=[str(p) for p in parameters.get("positions", []) if p is not None],
            locations=[str(loc) for loc in parameters.get("locations", []) if loc is not None],
            uploads=uploads,
            location_country=str(parameters.get("location_country", "IN")).strip() or "IN",
            location_city=str(parameters.get("location_city", "Mumbai")),
            linkedin_profile_url=str(parameters.get("linkedin_profile_url", "")),
            full_name=str(parameters.get("full_name", "")),
            first_name=str(parameters.get("first_name", "")),
            last_name=str(parameters.get("last_name", "")),
            form_email=str(parameters.get("form_email", "")),
            github_url=str(parameters.get("github_url", "")),
            blacklist=[str(v) for v in parameters.get("blacklist", []) if v],
            blacklist_titles=[
                str(v)
                for v in (
                    parameters.get("blacklist_titles")
                    or parameters.get("blackListTitles")
                    or parameters.get("blacklistTitles")
                    or []
                )
                if v
            ],
            filters=parameters.get("filters", {}),
            locators=parameters.get("locators", {}),
            experience_level=experience_level,
            date_posted=str(parameters.get("date_posted", "")).strip(),
            workplace_types=workplace_types,
            job_types=job_types,
            ans_yaml_path=str(parameters.get("ans_yaml_path", "questions_answers.yaml")),
            results_filename=str(Path(results_filename).expanduser()),
            events_filename=str(
                Path(parameters.get("events_filename", "logs/events.jsonl")).expanduser()
            ),
            cookies_path=str(
                Path(parameters.get("cookies_path", ".auth/linkedin_cookies.json")).expanduser()
            ),
            profile_id=str(parameters.get("profile_id", "default")).strip() or "default",
            enable_external_ats=_to_bool(parameters.get("enable_external_ats", False), default=False),
            allowed_ats_providers=[
                str(p)
                for p in parameters.get("allowed_ats_providers", ["greenhouse", "lever"])
                if p
            ],
            remote_locators_url=str(
                parameters.get("remote_locators_url") or os.getenv("LOCATOR_MANIFEST_URL", "")
            ).strip(),
            auto_update_locators=_to_bool(parameters.get("auto_update_locators", False), default=False),
            self_healing_enabled=_to_bool(parameters.get("self_healing_enabled", True), default=True),
            follow_company=_to_bool(parameters.get("follow_company", False), default=False),
            follow_company_required=_to_bool(parameters.get("follow_company_required", False), default=False),
            performance_mode=perf_mode,
            runtime=runtime,
        )
