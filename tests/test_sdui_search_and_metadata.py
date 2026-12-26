"""Regression tests for SDUI search cards, pagination offset, metadata extraction, and orchestrator skips."""

from __future__ import annotations

import time
from unittest.mock import MagicMock

from selenium.webdriver.common.by import By

from easy_apply_automator.app.orchestrator import LinkedInEasyApplyOrchestrator
from easy_apply_automator.app.search_loop import SearchLoopMixin
from easy_apply_automator.qa.relevance_scorer import RelevanceScorer
from easy_apply_automator.services.diagnostics_service import DiagnosticsService


class DummySearchBot(SearchLoopMixin):
    def __init__(self) -> None:
        self.browser = MagicMock()
        self.experience_level = [1]
        self.stop_requested = False
        self.session_deadline = time.time() + 60
        self.max_pages_per_search = 3
        self.blacklist: list[str] = []
        self.appliedJobIDs: list[str] = []
        self.locator = {"search": (By.CLASS_NAME, "jobs-search-results-list")}
        self._seen_session_job_ids: set[str] = set()
        self.date_posted = "past_week"
        self.workplace_types = ["remote"]
        self.job_types = ["internship"]
        self.events: list[tuple[str, dict]] = []

    def log_event(self, event: str, **kwargs) -> None:
        self.events.append((event, kwargs))


class TestSearchLoopOffsetAndURL:
    def test_applications_loop_fetches_start_zero_only_once(self):
        bot = DummySearchBot()
        recorded_starts: list[int] = []

        def fake_next_jobs_page(position, location, jobs_per_page, experience_level=None):
            recorded_starts.append(jobs_per_page)
            return bot.browser, jobs_per_page + 25

        bot.next_jobs_page = fake_next_jobs_page
        bot.extract_job_cards_batch = MagicMock(
            return_value=[{"job_id": "1001", "title": "Python Intern", "company": "Acme", "applied": True, "has_easy_apply": True}]
        )
        bot.apply_loop_batch = MagicMock()

        bot.applications_loop("Python Intern", "Mumbai")
        assert recorded_starts == [0, 25, 50]

    def test_build_search_url_uses_removeprefix_not_lstrip(self):
        bot = DummySearchBot()
        url = bot.build_search_url("QA Engineer", "noida", 0)
        assert "location=noida" in url

        url_prefixed = bot.build_search_url("QA Engineer", "&location=Noida", 0)
        assert "location=Noida" in url_prefixed


class TestSDUISearchCardsAndDedup:
    def test_extract_job_card_ids_supports_sdui_componentkey_and_avoids_applied_ai_false_skip(self):
        bot = DummySearchBot()

        sdui_card_applied_ai = MagicMock()
        sdui_card_applied_ai.text = "Applied AI Engineer\nAcme\nIndia (Remote)\nEasy Apply"
        sdui_card_applied_ai.get_attribute.side_effect = (
            lambda attr: "job-card-component-ref-4501111111" if attr == "componentkey" else ""
        )

        sdui_card_already_applied = MagicMock()
        sdui_card_already_applied.text = "Support Engineer\nCrewlia\nIndia (Remote)\nApplied · Easy Apply"
        sdui_card_already_applied.get_attribute.side_effect = (
            lambda attr: "job-card-component-ref-4502222222" if attr == "componentkey" else ""
        )

        def find_elements(by, sel):
            if "job-card-component-ref-" in sel:
                return [sdui_card_applied_ai, sdui_card_already_applied]
            return []

        bot.browser.find_elements.side_effect = find_elements
        ids = bot.extract_job_card_ids()
        assert "4501111111" in ids
        assert "4502222222" not in ids

    def test_apply_loop_batch_deduplicates_reposted_company_title_after_success(self):
        bot = DummySearchBot()
        applied_ids: list[str] = []

        def fake_apply(job_id: str) -> bool:
            applied_ids.append(job_id)
            bot.last_job_reason = "submitted"
            return True

        bot.apply_to_job = fake_apply
        cards = [
            {"job_id": "4503653425", "title": "Software Engineer (AI / Automation)", "company": "Versatile Club Employer of Record", "applied": False, "has_easy_apply": True},
            {"job_id": "4503657262", "title": "Software Engineer (AI / Automation)", "company": "Versatile Club Employer of Record", "applied": False, "has_easy_apply": True},
            {"job_id": "4503655411", "title": "Software Engineer (AI / Automation)", "company": "Versatile Club Employer of Record", "applied": False, "has_easy_apply": True},
        ]
        bot.apply_loop_batch(cards)
        assert applied_ids == ["4503653425"]
        assert any(e[1].get("reason") == "duplicate_company_title_in_session" for e in bot.events)


class TestSDUIMetadataExtraction:
    def test_extract_job_metadata_parses_semantic_job_details_and_force_refresh(self):
        bot = MagicMock()
        bot.current_job_id = "4506389387"
        bot._cached_job_metadata_id = "4506389387"
        bot._cached_job_metadata = {"job_id": "4506389387", "job_link": "https://www.linkedin.com/jobs/view/4506389387/apply/", "location": None}
        bot.browser.title = "Technical Support Engineer | LinkedIn"
        bot.browser.current_url = "https://www.linkedin.com/jobs/search-results/?currentJobId=4506389387"
        bot.browser.page_source = """
        <div data-sdui-screen="com.linkedin.sdui.flagshipnav.jobs.SemanticJobDetails">
          <p>Crewlia</p>
          <p>Associate Forward Deployed Engineer (aFDE)</p>
          <p>India · Reposted 29 minutes ago · 72 applicants</p>
          <h2>Application status</h2>
          <p>Application submitted</p>
          <h2>About the job</h2>
          <p>Remote role details</p>
        </div>
        """

        svc = DiagnosticsService(bot)
        meta = svc.extract_job_metadata(job_id="4506389387", force_refresh=True)
        assert meta["company"] == "Crewlia"
        assert meta["job_title"] == "Associate Forward Deployed Engineer (aFDE)"
        assert meta["location"] == "India"
        assert meta["job_link"] == "https://www.linkedin.com/jobs/search-results/?currentJobId=4506389387"


class TestOrchestratorSkipAccounting:
    def _make_orchestrator(self) -> LinkedInEasyApplyOrchestrator:
        bot = LinkedInEasyApplyOrchestrator.__new__(LinkedInEasyApplyOrchestrator)
        bot.browser = MagicMock()
        bot.browser.title = "Cloud Operations Architect | Jobgether | LinkedIn"
        bot.experience_level = [1]
        bot.log_event = MagicMock()
        bot._extract_job_metadata = MagicMock(return_value={"job_id": "4504426835", "job_title": "Cloud Operations Architect", "company": "Jobgether"})
        bot.write_to_file = MagicMock()
        bot._update_session_throughput = MagicMock()
        bot._dump_failure_snapshot = MagicMock()
        bot._finish_job_debug_trace = MagicMock()
        bot.circuit_breaker = MagicMock()
        bot._current_job_timings = {"start_time": time.time(), "navigation_ms": 10.0, "form_fill_ms": 0.0}
        bot.auto_answer = None
        bot.llm_client = None
        return bot

    def test_blacklisted_skip_is_not_counted_as_attempted(self):
        bot = self._make_orchestrator()
        bot._current_job_failure_snapshot_taken = False
        result = bot._record_job_result("4504426835", MagicMock(), False, "title_blacklisted", "* Blacklisted")
        assert result is False
        bot._update_session_throughput.assert_called_once_with(reason="title_blacklisted", attempted=False, result=False)
        bot.write_to_file.assert_called_once()
        assert bot.write_to_file.call_args[0][0] is False
        bot._dump_failure_snapshot.assert_not_called()

    def test_duplicate_failure_snapshot_is_suppressed(self):
        bot = self._make_orchestrator()
        bot._current_job_failure_snapshot_taken = True
        bot._record_job_result("4506389387", MagicMock(), False, "apply_flow_failed", "* Failed")
        bot._dump_failure_snapshot.assert_not_called()


class TestRelevanceScorerNewResumeKeywords:
    def test_new_aiops_and_reliability_roles_are_relevant(self):
        scorer = RelevanceScorer()
        for title in ("AIOps Engineer Intern", "Site Reliability Engineer Intern", "IT Operations Analyst", "Incident Management Intern"):
            assert scorer.is_relevant(title), f"Expected '{title}' to be relevant"


class TestRound2SnapshotFixes:
    def test_extract_job_metadata_handles_sdui_job_details_without_semantic_prefix(self):
        bot = MagicMock()
        bot.current_job_id = "4504973392"
        bot.browser.title = "Azure Data Bricks Engineer_Data Bricks Certified_5+yrs | Zorba AI | LinkedIn"
        bot.browser.current_url = "https://www.linkedin.com/jobs/view/4504973392/"
        bot.browser.page_source = """
        <div data-sdui-screen="com.linkedin.sdui.flagshipnav.jobs.JobDetails">
          <p>Zorba AI</p>
          <p>Azure Data Bricks Engineer_Data Bricks Certified_5+yrs</p>
          <p>India · 2 days ago · Over 100 applicants</p>
        </div>
        """
        meta = DiagnosticsService(bot).extract_job_metadata("4504973392", force_refresh=True)
        assert meta["company"] == "Zorba AI"
        assert meta["location"] == "India"

    def test_experience_level_filter_blocks_5_plus_yrs_and_expert_titles(self):
        bot = DummySearchBot()
        bot.experience_level = [1]
        for title in (
            "Azure Data Bricks Engineer_Data Bricks Certified_5+yrs | Zorba AI | LinkedIn",
            "Expert Data Engineer (India-Remote) | CloudLabs Inc | LinkedIn",
            "Data Architect | BlackStone eIT | LinkedIn",
        ):
            bot.browser.title = title
            assert bot._matches_selected_experience_level() is False, f"Expected '{title}' to be blocked"

    def test_handle_stalled_step_marks_snapshot_taken_to_prevent_duplicates(self):
        from easy_apply_automator.services.apply_flow_service import ApplyFlowService

        svc = ApplyFlowService.__new__(ApplyFlowService)
        bot = MagicMock()
        bot._current_job_failure_snapshot_taken = False
        svc.bot = bot
        svc.collect_apply_stall_diagnostics = MagicMock(return_value={
            "validation_errors": [],
            "required_empty_count": 0,
            "unanswered_radios_count": 1,
        })
        svc.recover_validation_blockers = MagicMock(return_value=0)
        should_break, _, _, _ = svc._handle_stalled_step(
            state="review", progress=80, loop=7, recovery_attempts=1, unchanged_loops=4, last_transition=0.0
        )
        assert should_break is True
        assert bot._current_job_failure_snapshot_taken is True

