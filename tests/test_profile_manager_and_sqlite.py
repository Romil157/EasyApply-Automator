"""Tests for multi-session profile switching, isolation, and SQLite WAL repository."""

from __future__ import annotations

import concurrent.futures
from pathlib import Path

import pytest

from easy_apply_automator.app.runner import build_cli_parser
from easy_apply_automator.dashboard.server import create_dashboard_app
from easy_apply_automator.domain.models import AppConfig
from easy_apply_automator.infra.profile_manager import ProfileManager
from easy_apply_automator.infra.repositories import ResultsRepository
from easy_apply_automator.infra.sqlite_repository import SQLiteRepository


class TestProfileManager:
    def test_default_profile_paths(self, tmp_path: Path):
        pm = ProfileManager(profiles_root=tmp_path / ".profiles", base_workspace=tmp_path)
        paths = pm.get_profile_paths("default")

        assert paths.profile_id == "default"
        assert paths.config_path == tmp_path / "config.yaml"
        assert paths.qa_path == tmp_path / "questions_answers.yaml"
        assert paths.resume_path == tmp_path / "resume.md"
        assert paths.cookies_path == tmp_path / ".auth" / "linkedin_cookies.json"

    def test_custom_profile_paths_isolation(self, tmp_path: Path):
        pm = ProfileManager(profiles_root=tmp_path / ".profiles", base_workspace=tmp_path)
        paths = pm.get_profile_paths("client_acme")

        assert paths.profile_id == "client_acme"
        assert paths.root_dir == tmp_path / ".profiles" / "client_acme"
        assert paths.config_path == tmp_path / ".profiles" / "client_acme" / "config.yaml"
        assert paths.qa_path == tmp_path / ".profiles" / "client_acme" / "questions_answers.yaml"
        assert paths.resume_path == tmp_path / ".profiles" / "client_acme" / "resume.md"
        assert paths.cookies_path == tmp_path / ".profiles" / "client_acme" / ".auth" / "linkedin_cookies.json"

    def test_create_profile_clones_configs_and_metadata(self, tmp_path: Path):
        # Create seed files in root
        (tmp_path / "config.yaml").write_text("positions: ['Engineer']\nlocations: ['Remote']\n", encoding="utf-8")
        (tmp_path / "questions_answers.yaml").write_text("version: 1\nrules: []\n", encoding="utf-8")
        (tmp_path / "resume.md").write_text("# Candidate Base\n", encoding="utf-8")

        pm = ProfileManager(profiles_root=tmp_path / ".profiles", base_workspace=tmp_path)
        paths = pm.create_profile("client_beta", name="Client Beta Corp")

        assert paths.exists()
        assert (paths.root_dir / "metadata.json").exists()
        assert paths.config_path.read_text(encoding="utf-8") == (tmp_path / "config.yaml").read_text(encoding="utf-8")
        assert paths.qa_path.read_text(encoding="utf-8") == (tmp_path / "questions_answers.yaml").read_text(encoding="utf-8")
        assert paths.resume_path.read_text(encoding="utf-8") == (tmp_path / "resume.md").read_text(encoding="utf-8")

    def test_create_profile_invalid_id_raises(self, tmp_path: Path):
        pm = ProfileManager(profiles_root=tmp_path / ".profiles", base_workspace=tmp_path)
        with pytest.raises(ValueError):
            pm.create_profile("   ")
        with pytest.raises(ValueError):
            pm.create_profile("default")

    def test_list_profiles_and_active_switching(self, tmp_path: Path):
        (tmp_path / "config.yaml").write_text("positions: ['A']\nlocations: ['B']\n", encoding="utf-8")
        pm = ProfileManager(profiles_root=tmp_path / ".profiles", base_workspace=tmp_path)
        pm.create_profile("agency_client_1", name="Agency Client 1")
        pm.create_profile("agency_client_2", name="Agency Client 2")

        profiles = pm.list_profiles()
        pids = [p["profile_id"] for p in profiles]
        assert "default" in pids
        assert "agency_client_1" in pids
        assert "agency_client_2" in pids

        assert pm.get_active_profile_id() == "default"
        pm.set_active_profile_id("agency_client_1")
        assert pm.get_active_profile_id() == "agency_client_1"

        updated_profiles = pm.list_profiles()
        active = [p for p in updated_profiles if p["is_active"]]
        assert len(active) == 1
        assert active[0]["profile_id"] == "agency_client_1"


class TestSQLiteRepository:
    @pytest.fixture
    def sqlite_repo(self, tmp_path: Path) -> SQLiteRepository:
        db_path = tmp_path / "test_automator.db"
        return SQLiteRepository(db_path=db_path)

    def test_record_application_and_query(self, sqlite_repo: SQLiteRepository):
        record = {
            "job_id": "job_12345",
            "job_title": "Python Developer",
            "company": "Tech Corp",
            "location": "Remote",
            "result": True,
            "reason": "submitted",
            "timestamp": "2026-10-19T10:00:00",
        }
        sqlite_repo.record_application(record, profile_id="client_one")

        apps = sqlite_repo.get_applications(profile_id="client_one")
        assert len(apps) == 1
        assert apps[0]["job_id"] == "job_12345"
        assert apps[0]["result"] == 1
        assert apps[0]["company"] == "Tech Corp"

        # Idempotent update on duplicate (profile_id, job_id)
        record["reason"] = "already_applied"
        sqlite_repo.record_application(record, profile_id="client_one")
        apps_updated = sqlite_repo.get_applications(profile_id="client_one")
        assert len(apps_updated) == 1
        assert apps_updated[0]["reason"] == "already_applied"

    def test_record_qa_resolution(self, sqlite_repo: SQLiteRepository):
        qa = {
            "job_id": "job_999",
            "question": "How many years of Python experience?",
            "answer": "3",
            "tier": "skill_year",
            "rule_id": "python",
        }
        sqlite_repo.record_qa_resolution(qa, profile_id="default")

        with sqlite_repo._get_connection() as conn:
            rows = conn.execute("SELECT * FROM qa_audit_log WHERE job_id = 'job_999'").fetchall()
            assert len(rows) == 1
            assert rows[0]["answer_text"] == "3"
            assert rows[0]["tier"] == "skill_year"

    def test_profile_analytics(self, sqlite_repo: SQLiteRepository):
        sqlite_repo.record_application(
            {"job_id": "1", "company": "Company A", "job_title": "Dev", "result": True},
            profile_id="prof_a",
        )
        sqlite_repo.record_application(
            {"job_id": "2", "company": "Company A", "job_title": "Dev", "result": False},
            profile_id="prof_a",
        )
        sqlite_repo.record_application(
            {"job_id": "3", "company": "Company B", "job_title": "QA", "result": True},
            profile_id="prof_b",
        )

        analytics_a = sqlite_repo.get_profile_analytics("prof_a")
        assert analytics_a["total_processed"] == 2
        assert analytics_a["total_submitted"] == 1
        assert analytics_a["total_failed"] == 1
        assert analytics_a["success_rate_pct"] == 50.0

        analytics_all = sqlite_repo.get_profile_analytics()
        assert analytics_all["total_processed"] == 3
        assert analytics_all["total_submitted"] == 2

    def test_load_recent_applied_ids(self, sqlite_repo: SQLiteRepository):
        sqlite_repo.record_application({"job_id": "job_recent_1", "result": True}, profile_id="p1")
        sqlite_repo.record_application({"job_id": "job_recent_2", "result": False}, profile_id="p1")

        recent_ids = sqlite_repo.load_recent_applied_ids(profile_id="p1", days=1)
        assert "job_recent_1" in recent_ids
        assert "job_recent_2" in recent_ids

    def test_concurrent_sqlite_writes(self, sqlite_repo: SQLiteRepository):
        def write_app(idx: int):
            sqlite_repo.record_application(
                {
                    "job_id": f"concurrent_job_{idx}",
                    "company": f"Company {idx % 3}",
                    "job_title": "Software Engineer",
                    "result": (idx % 2 == 0),
                },
                profile_id=f"profile_{idx % 2}",
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
            futures = [executor.submit(write_app, i) for i in range(40)]
            for f in concurrent.futures.as_completed(futures):
                f.result()

        apps = sqlite_repo.get_applications(limit=100)
        assert len(apps) == 40


class TestDualWritingAndRunnerWiring:
    def test_results_repository_dual_writes_to_sqlite(self, tmp_path: Path):
        json_file = tmp_path / "results" / "test_results.json"
        db_file = tmp_path / "results" / "automator.db"
        sqlite_repo = SQLiteRepository(db_path=db_file)

        repo = ResultsRepository(
            filename=str(json_file),
            profile_id="agency_client_x",
            sqlite_repo=sqlite_repo,
        )

        record = {
            "job_id": "dual_write_job_1",
            "job_title": "Backend Architect",
            "company": "Cloud Corp",
            "location": "Remote",
            "result": True,
            "reason": "submitted",
            "timestamp": "2026-10-19T12:00:00",
        }
        repo.append(record)

        # Verify JSON file has record
        assert json_file.exists()
        # Verify SQLite has record
        sqlite_apps = sqlite_repo.get_applications(profile_id="agency_client_x")
        assert len(sqlite_apps) == 1
        assert sqlite_apps[0]["job_id"] == "dual_write_job_1"
        assert sqlite_apps[0]["company"] == "Cloud Corp"

    def test_cli_parser_includes_profile_argument(self):
        parser = build_cli_parser()
        args = parser.parse_args(["--profile", "client_special"])
        assert args.profile == "client_special"

    def test_app_config_profile_id_default(self):
        cfg = AppConfig.from_dict({"positions": ["Engineer"], "locations": ["Remote"]}, results_filename="res.json")
        assert cfg.profile_id == "default"


class TestDashboardProfileEndpoints:
    @pytest.fixture
    def test_client(self, tmp_path: Path):
        qa_file = tmp_path / "questions_answers.yaml"
        qa_file.write_text("version: 1\nprofile:\n  years: {}\nrules: []\n", encoding="utf-8")
        results_dir = tmp_path / "results"
        results_dir.mkdir()
        events_log = tmp_path / "logs" / "events.jsonl"
        events_log.parent.mkdir()
        events_log.write_text("", encoding="utf-8")

        app = create_dashboard_app(
            config_path=str(tmp_path / "config.yaml"),
            qa_path=str(qa_file),
            results_dir=str(results_dir),
            events_log_path=str(events_log),
        )
        app.testing = True
        return app.test_client()

    def test_api_profiles_list_and_create(self, test_client):
        # List profiles
        resp = test_client.get("/api/profiles")
        assert resp.status_code == 200
        data = resp.get_json()
        assert "profiles" in data
        assert any(p["profile_id"] == "default" for p in data["profiles"])

        # Create profile
        resp_create = test_client.post(
            "/api/profiles",
            json={"profile_id": "test_agency_candidate", "name": "Candidate Alpha"},
        )
        assert resp_create.status_code == 200
        assert resp_create.get_json()["success"] is True

        # Switch profile
        resp_switch = test_client.post(
            "/api/profiles/switch",
            json={"profile_id": "test_agency_candidate"},
        )
        assert resp_switch.status_code == 200
        assert resp_switch.get_json()["active_profile"] == "test_agency_candidate"

        # Analytics for profile
        resp_analytics = test_client.get("/api/profiles/test_agency_candidate/analytics")
        assert resp_analytics.status_code == 200
        assert "analytics" in resp_analytics.get_json()
