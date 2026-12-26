"""Flask application backend for EasyApply Automator Web Dashboard."""

from __future__ import annotations

import glob
import json
import logging
from pathlib import Path
from typing import Any

import yaml
from flask import Flask, jsonify, render_template, request

from easy_apply_automator.config.locator_sync import LocatorRegistryService
from easy_apply_automator.infra.profile_manager import ProfileManager
from easy_apply_automator.infra.sqlite_repository import SQLiteRepository
from easy_apply_automator.qa.auto_answer import AutoAnswer
from easy_apply_automator.qa.llm_client import LLMClient
from easy_apply_automator.services.onboarding_service import ResumeIngestionService


def create_dashboard_app(
    config_path: str = "config.yaml",
    qa_path: str = "questions_answers.yaml",
    results_dir: str = "results",
    events_log_path: str = "logs/events.jsonl",
) -> Flask:
    """Factory creating the Flask web dashboard app."""
    app = Flask(
        __name__,
        template_folder=str(Path(__file__).parent / "templates"),
        static_folder=None,
    )
    # Disable noisy Flask logs for clean terminal output
    log = logging.getLogger("werkzeug")
    log.setLevel(logging.WARNING)

    def _get_qa_data() -> dict[str, Any]:
        p = Path(qa_path)
        if not p.exists():
            example_p = Path("questions_answers.example.yaml")
            if example_p.exists():
                p = example_p
        if p.exists():
            with open(p, encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
                if isinstance(data, dict):
                    return data
        return {"version": 1, "defaults": {}, "profile": {}, "rules": []}

    def _save_qa_data(data: dict[str, Any]) -> None:
        p = Path(qa_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            yaml.dump(data, f, sort_keys=False, allow_unicode=True)

    @app.route("/")
    def index():
        return render_template("index.html")

    @app.route("/api/dates", methods=["GET"])
    def get_dates():
        dates_set = set()
        base_path = Path(results_dir)
        if base_path.exists():
            for p in base_path.iterdir():
                if p.is_dir() and len(p.name) == 10 and p.name.count("-") == 2:
                    dates_set.add(p.name)

        result_files = glob.glob(f"{results_dir}/**/*.json", recursive=True)
        for rf in result_files:
            try:
                stem = Path(rf).stem
                if len(stem) >= 10 and stem[:10].count("-") == 2 and stem[:4].isdigit():
                    dates_set.add(stem[:10])
                else:
                    with open(rf, encoding="utf-8") as f:
                        content = json.load(f)
                        if isinstance(content, list):
                            for item in content[:5]:
                                ts = item.get("timestamp")
                                if ts and len(ts) >= 10 and ts[:10].count("-") == 2:
                                    dates_set.add(ts[:10])
            except Exception:
                continue

        sorted_dates = sorted(dates_set, reverse=True)
        return jsonify({"dates": sorted_dates, "count": len(sorted_dates)})

    @app.route("/api/status", methods=["GET"])
    def get_status():
        date_filter = request.args.get("date", "").strip()
        total_processed = 0
        total_submitted = 0
        total_failed = 0
        latest_timestamp = None
        result_files = sorted(glob.glob(f"{results_dir}/**/*.json", recursive=True))

        for rf in result_files:
            try:
                with open(rf, encoding="utf-8") as f:
                    content = json.load(f)
                    if isinstance(content, list):
                        for item in content:
                            ts = item.get("timestamp") or ""
                            if date_filter:
                                item_date = ts[:10] if len(ts) >= 10 else ""
                                file_matches = date_filter in rf.replace("\\", "/")
                                if item_date != date_filter and not file_matches:
                                    continue

                            total_processed += 1
                            if item.get("result"):
                                total_submitted += 1
                            else:
                                total_failed += 1
                            if ts and (latest_timestamp is None or ts > latest_timestamp):
                                latest_timestamp = ts
            except Exception:
                continue

        success_rate = (
            round((total_submitted / total_processed) * 100.0, 1)
            if total_processed > 0
            else 0.0
        )

        return jsonify({
            "status": "online",
            "date": date_filter or None,
            "total_processed": total_processed,
            "total_submitted": total_submitted,
            "total_failed": total_failed,
            "success_rate_pct": success_rate,
            "latest_activity": latest_timestamp,
            "result_files_count": len(result_files),
        })

    @app.route("/api/results", methods=["GET"])
    def get_results():
        limit = int(request.args.get("limit", 200))
        filter_status = request.args.get("status", "").lower()
        search_query = request.args.get("q", "").lower()
        date_filter = request.args.get("date", "").strip()

        jobs = []
        date_submitted = 0
        date_skipped = 0
        result_files = sorted(glob.glob(f"{results_dir}/**/*.json", recursive=True), reverse=True)

        for rf in result_files:
            try:
                with open(rf, encoding="utf-8") as f:
                    items = json.load(f)
                    if isinstance(items, list):
                        for item in items:
                            ts = item.get("timestamp") or ""
                            if date_filter:
                                item_date = ts[:10] if len(ts) >= 10 else ""
                                file_matches = date_filter in rf.replace("\\", "/")
                                if item_date != date_filter and not file_matches:
                                    continue

                            is_submitted = bool(item.get("result"))
                            status_str = "submitted" if is_submitted else "skipped"

                            if is_submitted:
                                date_submitted += 1
                            else:
                                date_skipped += 1

                            if filter_status and filter_status != status_str:
                                continue
                            if search_query:
                                title = (item.get("job_title") or item.get("title") or "").lower()
                                company = (item.get("company") or "").lower()
                                jid = str(item.get("job_id") or "")
                                if (
                                    search_query not in title
                                    and search_query not in company
                                    and search_query not in jid
                                ):
                                    continue

                            jobs.append(item)
                            if len(jobs) >= limit:
                                break
            except Exception:
                continue
            if len(jobs) >= limit:
                break

        return jsonify({
            "jobs": jobs,
            "count": len(jobs),
            "date": date_filter or None,
            "summary": {
                "total": date_submitted + date_skipped,
                "submitted": date_submitted,
                "skipped": date_skipped,
            },
        })

    @app.route("/api/events", methods=["GET"])
    def get_events():
        limit = int(request.args.get("limit", 50))
        events = []
        p = Path(events_log_path)
        if p.exists():
            try:
                with open(p, encoding="utf-8") as f:
                    lines = f.readlines()
                    for line in reversed(lines[-limit:]):
                        line_str = line.strip()
                        if line_str:
                            try:
                                events.append(json.loads(line_str))
                            except Exception:
                                pass
            except Exception:
                pass
        return jsonify({"events": events, "count": len(events)})

    @app.route("/api/qa", methods=["GET"])
    def get_qa():
        return jsonify(_get_qa_data())

    @app.route("/api/qa/rule", methods=["POST"])
    def save_qa_rule():
        payload = request.get_json(force=True) or {}
        rule_id = payload.get("id", "").strip()
        patterns = payload.get("match_any", [])
        answer = payload.get("answer", "")

        if not rule_id or not patterns or answer is None:
            return jsonify({"error": "Fields 'id', 'match_any', and 'answer' are required."}), 400

        data = _get_qa_data()
        rules = data.setdefault("rules", [])

        # Check if updating existing rule
        found = False
        for idx, r in enumerate(rules):
            if r.get("id") == rule_id:
                rules[idx] = {
                    "id": rule_id,
                    "match_any": patterns if isinstance(patterns, list) else [patterns],
                    "answer": str(answer),
                }
                found = True
                break

        if not found:
            rules.append({
                "id": rule_id,
                "match_any": patterns if isinstance(patterns, list) else [patterns],
                "answer": str(answer),
            })

        _save_qa_data(data)
        return jsonify({"success": True, "rule_id": rule_id})

    @app.route("/api/qa/rule/<rule_id>", methods=["DELETE"])
    def delete_qa_rule(rule_id: str):
        data = _get_qa_data()
        rules = data.get("rules", [])
        initial_len = len(rules)
        data["rules"] = [r for r in rules if r.get("id") != rule_id]

        if len(data["rules"]) == initial_len:
            return jsonify({"error": f"Rule '{rule_id}' not found."}), 404

        _save_qa_data(data)
        return jsonify({"success": True, "deleted_rule_id": rule_id})

    @app.route("/api/qa/profile", methods=["POST"])
    def update_profile():
        payload = request.get_json(force=True) or {}
        data = _get_qa_data()
        profile = data.setdefault("profile", {})

        if "years" in payload and isinstance(payload["years"], dict):
            profile.setdefault("years", {}).update(payload["years"])
        if "work_auth" in payload and isinstance(payload["work_auth"], dict):
            profile.setdefault("work_auth", {}).update(payload["work_auth"])

        _save_qa_data(data)
        return jsonify({"success": True, "profile": profile})

    @app.route("/api/qa/test", methods=["POST"])
    def test_qa_question():
        payload = request.get_json(force=True) or {}
        question = (payload.get("question") or "").strip()
        if not question:
            return jsonify({"error": "Question field is required"}), 400

        mock_logger = logging.getLogger("qa_test")
        auto_ans = AutoAnswer(
            qa_file=None,
            ans_yaml_path=Path(qa_path),
            salary=str(payload.get("salary", "180000")),
            hourly_rate=str(payload.get("hourly_rate", "150")),
            answers={},
            log=mock_logger,
            full_name="Candidate Full Name",
            first_name="Candidate",
            last_name="Name",
            form_email="candidate@example.com",
            phone_number="+1 555-0199",
            github_url="https://github.com/candidate",
            location_city="New York",
        )

        answer = auto_ans.ans_question(question)
        return jsonify({
            "question": question,
            "answer": answer,
        })

    @app.route("/onboarding")
    def onboarding():
        return render_template("onboarding.html")

    @app.route("/api/onboarding/test-llm", methods=["POST"])
    def test_onboarding_llm():
        qa_data = _get_qa_data()
        payload = request.get_json(silent=True) or {}
        provider = payload.get("provider") or qa_data.get("ai", {}).get("provider", "")
        model = payload.get("model") or qa_data.get("ai", {}).get("model", "")
        api_key = payload.get("api_key") or ""

        # Configure temporary client for test
        client_cfg = dict(qa_data)
        if provider:
            client_cfg.setdefault("ai", {})["provider"] = provider
        if model:
            client_cfg.setdefault("ai", {})["model"] = model
        if api_key:
            if provider == "gemini":
                client_cfg.setdefault("ai", {})["gemini_api_key"] = api_key
            elif provider == "groq":
                client_cfg.setdefault("ai", {})["groq_api_key"] = api_key
            elif provider == "openai":
                client_cfg.setdefault("ai", {})["openai_api_key"] = api_key
            elif provider == "anthropic":
                client_cfg.setdefault("ai", {})["anthropic_api_key"] = api_key

        client = LLMClient.from_env_or_config(client_cfg)
        is_avail = client.is_available()
        return jsonify({
            "success": is_avail,
            "provider": client.provider,
            "model": client.model,
            "available": is_avail,
            "message": "AI provider connection configured." if is_avail else "AI credentials not set or incomplete.",
        })

    @app.route("/api/onboarding/upload-resume", methods=["POST"])
    def upload_resume_and_extract():
        qa_data = _get_qa_data()
        llm = LLMClient.from_env_or_config(qa_data)
        ingestion = ResumeIngestionService(llm_client=llm)

        raw_text = ""
        filename = ""

        # Check for uploaded file
        if "file" in request.files:
            file_obj = request.files["file"]
            filename = file_obj.filename or "resume.pdf"
            content_bytes = file_obj.read()
            raw_text = ingestion.extract_text_from_file(content_bytes=content_bytes, filename=filename)
        elif request.is_json:
            json_body = request.get_json(silent=True) or {}
            if "text" in json_body:
                raw_text = str(json_body["text"]).strip()
            elif "file_path" in json_body:
                raw_text = ingestion.extract_text_from_file(file_path=json_body["file_path"])
        else:
            raw_text = request.form.get("text", "").strip()

        if not raw_text:
            return jsonify({"error": "No resume file or text content provided."}), 400

        extracted = ingestion.extract_profile_data(raw_text, llm_client=llm)
        return jsonify({
            "success": True,
            "filename": filename,
            "raw_text_length": len(raw_text),
            "extracted": extracted,
        })

    @app.route("/api/onboarding/apply-config", methods=["POST"])
    def apply_onboarding_config():
        payload = request.get_json(force=True) or {}
        extracted = payload.get("extracted")
        if not extracted or not isinstance(extracted, dict):
            return jsonify({"error": "Missing or invalid extracted data."}), 400

        target_profile_id = str(payload.get("profile_id") or "default").strip()
        effective_qa_path = qa_path
        effective_resume_path = "resume.md"
        effective_env_path = ".env"

        if target_profile_id != "default":
            pm = ProfileManager()
            prof_paths = pm.create_profile(
                target_profile_id, name=str(extracted.get("full_name") or "")
            )
            effective_qa_path = str(prof_paths.qa_path)
            effective_resume_path = str(prof_paths.resume_path)
            effective_env_path = str(prof_paths.env_path)

        ingestion = ResumeIngestionService()
        apply_qa = bool(payload.get("apply_qa", True))
        apply_resume = bool(payload.get("apply_resume", True))
        apply_env = bool(payload.get("apply_env", True))

        if apply_qa:
            ingestion.merge_qa_profile(extracted, qa_path=effective_qa_path)

        if apply_resume and extracted.get("markdown_resume"):
            ingestion.save_resume_markdown(
                extracted["markdown_resume"], output_path=effective_resume_path
            )

        if apply_env:
            ingestion.persist_env_metadata(extracted, env_path=effective_env_path)

        return jsonify({
            "success": True,
            "profile_id": target_profile_id,
            "message": f"Candidate configuration applied to profile '{target_profile_id}' successfully.",
        })

    @app.route("/api/profiles", methods=["GET"])
    def list_profiles_route():
        pm = ProfileManager()
        profiles = pm.list_profiles()
        sqlite_repo = SQLiteRepository()
        for p in profiles:
            analytics = sqlite_repo.get_profile_analytics(p["profile_id"])
            p["total_processed"] = analytics["total_processed"]
            p["total_submitted"] = analytics["total_submitted"]
            p["success_rate_pct"] = analytics["success_rate_pct"]
        return jsonify({"profiles": profiles, "active_profile": pm.get_active_profile_id()})

    @app.route("/api/profiles", methods=["POST"])
    def create_profile_route():
        payload = request.get_json(force=True) or {}
        profile_id = (payload.get("profile_id") or "").strip()
        name = (payload.get("name") or "").strip()
        seed_from = (payload.get("seed_from") or "default").strip()
        if not profile_id:
            return jsonify({"error": "Profile ID is required"}), 400

        try:
            pm = ProfileManager()
            paths = pm.create_profile(profile_id=profile_id, name=name, seed_from=seed_from)
            sqlite_repo = SQLiteRepository()
            sqlite_repo.upsert_profile(profile_id, name=name)
            return jsonify({
                "success": True,
                "profile_id": paths.profile_id,
                "message": "Profile created successfully.",
            })
        except Exception as exc:
            return jsonify({"error": str(exc)}), 400

    @app.route("/api/profiles/switch", methods=["POST"])
    def switch_profile_route():
        payload = request.get_json(force=True) or {}
        profile_id = (payload.get("profile_id") or "default").strip()
        pm = ProfileManager()
        pm.set_active_profile_id(profile_id)
        sqlite_repo = SQLiteRepository()
        sqlite_repo.upsert_profile(profile_id, is_active=True)
        return jsonify({"success": True, "active_profile": profile_id})

    @app.route("/api/profiles/<profile_id>/analytics", methods=["GET"])
    def get_profile_analytics_route(profile_id: str):
        sqlite_repo = SQLiteRepository()
        analytics = sqlite_repo.get_profile_analytics(profile_id if profile_id != "all" else None)
        return jsonify({"success": True, "analytics": analytics})

    @app.route("/api/locators", methods=["GET"])
    def get_locators_route():
        registry = LocatorRegistryService(local_path="locators.yaml")
        return jsonify({"success": True, "data": registry.export_summary()})

    @app.route("/api/locators/sync", methods=["POST"])
    def sync_locators_route():
        payload = request.get_json(force=True) or {}
        remote_url = (payload.get("remote_url") or "").strip()
        registry = LocatorRegistryService(local_path="locators.yaml", remote_url=remote_url)
        ok = registry.sync_remote()
        return jsonify({
            "success": ok,
            "status": registry.last_sync_status,
            "message": "Remote locators synced successfully." if ok else "Remote locators sync failed.",
        }), (200 if ok else 400)

    @app.route("/api/locators/reload", methods=["POST"])
    def reload_locators_route():
        registry = LocatorRegistryService(local_path="locators.yaml")
        locators = registry.load_local()
        return jsonify({
            "success": True,
            "total_locators": len(locators),
            "message": f"Reloaded {len(locators)} locators from disk.",
        })

    @app.route("/api/locators/update", methods=["POST"])
    def update_locator_route():
        payload = request.get_json(force=True) or {}
        key = (payload.get("key") or "").strip()
        strategy = (payload.get("strategy") or "").strip()
        selector = (payload.get("selector") or "").strip()
        if not key or not strategy or not selector:
            return jsonify({"error": "Fields 'key', 'strategy', and 'selector' are required."}), 400

        registry = LocatorRegistryService(local_path="locators.yaml")
        ok = registry.update_locator(key, strategy, selector, source="manual")
        return jsonify({"success": ok, "key": key, "strategy": strategy, "selector": selector})

    return app
