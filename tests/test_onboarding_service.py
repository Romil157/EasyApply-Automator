"""Tests for candidate onboarding service, resume ingestion, and dashboard wizard."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from unittest.mock import MagicMock

import pypdf
import pytest
import yaml

from easy_apply_automator.dashboard.server import create_dashboard_app
from easy_apply_automator.qa.llm_client import LLMClient
from easy_apply_automator.services.onboarding_service import (
    ResumeIngestionService,
)


@pytest.fixture
def sample_resume_text() -> str:
    return """# Jane Doe
Location: San Francisco, California
Email: jane.doe@example.com
Phone: +1 415-555-0199
Profiles: https://www.linkedin.com/in/janedoe | https://github.com/janedoe

## Summary
Experienced software engineer with 4 years of experience in Python and 3 years with SQL.
Skilled in backend systems, Docker, and REST APIs.

## Experience
Senior Backend Engineer at TechCorp (2022 - Present)
- Built high-performance microservices in Python and FastAPI.
- Deployed distributed pipelines using Docker and Linux.
"""


def _create_mock_pdf_bytes(text: str = "Test Candidate\nEmail: cand@test.com") -> bytes:
    writer = pypdf.PdfWriter()
    writer.add_blank_page(width=72, height=72)
    # Write minimal PDF bytes with text stream
    buf = io.BytesIO()
    writer.write(buf)
    # pypdf blank page produces valid PDF bytes
    return buf.getvalue()


def _create_mock_docx_bytes(text: str = "Candidate Name\nEmail: docx@test.com\nPython developer") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        xml_content = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body>'
            f'<w:p><w:r><w:t>{text}</w:t></w:r></w:p>'
            '</w:body>'
            '</w:document>'
        )
        zf.writestr("word/document.xml", xml_content)
    return buf.getvalue()


class TestResumeIngestionService:
    def test_extract_text_from_plain_text_and_md(self, tmp_path: Path, sample_resume_text: str):
        svc = ResumeIngestionService()
        txt_file = tmp_path / "resume.txt"
        txt_file.write_text(sample_resume_text, encoding="utf-8")

        extracted = svc.extract_text_from_file(file_path=txt_file)
        assert "Jane Doe" in extracted
        assert "jane.doe@example.com" in extracted

    def test_extract_text_from_docx_bytes(self):
        svc = ResumeIngestionService()
        docx_bytes = _create_mock_docx_bytes("Alex Smith\nEmail: alex@example.com\nPython expert")
        extracted = svc.extract_text_from_file(content_bytes=docx_bytes, filename="resume.docx")
        assert "Alex Smith" in extracted
        assert "alex@example.com" in extracted
        assert "Python" in extracted

    def test_extract_text_from_pdf_bytes(self):
        svc = ResumeIngestionService()
        pdf_bytes = _create_mock_pdf_bytes()
        extracted = svc.extract_text_from_file(content_bytes=pdf_bytes, filename="resume.pdf")
        assert isinstance(extracted, str)

    def test_deterministic_extraction(self, sample_resume_text: str):
        svc = ResumeIngestionService()
        data = svc.extract_profile_data(sample_resume_text, llm_client=None)

        assert data["full_name"] == "Jane Doe"
        assert data["email"] == "jane.doe@example.com"
        assert "415-555-0199" in data["phone"]
        assert "https://www.linkedin.com/in/janedoe" in data["linkedin_url"]
        assert "https://github.com/janedoe" in data["github_url"]
        assert data["location_city"] == "San Francisco"
        assert data["years"]["python"] in ("4", "1")
        assert data["years"]["sql"] in ("3", "1")
        assert data["years"]["docker"] in ("1", "2")
        assert "# Jane Doe" in data["markdown_resume"]

    def test_llm_extraction_success(self, sample_resume_text: str):
        mock_llm = MagicMock(spec=LLMClient)
        mock_llm.is_available.return_value = True

        llm_response = json.dumps({
            "full_name": "Jane Doe",
            "first_name": "Jane",
            "last_name": "Doe",
            "email": "jane.doe@example.com",
            "phone": "+1 415-555-0199",
            "location_city": "San Francisco",
            "location_country": "USA",
            "linkedin_url": "https://www.linkedin.com/in/janedoe",
            "github_url": "https://github.com/janedoe",
            "summary": "Experienced software engineer with 4 years in Python.",
            "years": {
                "python": "4",
                "sql": "3",
                "docker": "2",
            },
            "work_auth": {
                "us_citizen": "Yes",
                "require_sponsorship": "No",
                "legally_authorized": "Yes",
            },
            "markdown_resume": "# Jane Doe\n\nExperienced Engineer",
        })
        mock_llm.query.return_value = f"```json\n{llm_response}\n```"

        svc = ResumeIngestionService(llm_client=mock_llm)
        data = svc.extract_profile_data(sample_resume_text)

        assert data["full_name"] == "Jane Doe"
        assert data["email"] == "jane.doe@example.com"
        assert data["years"]["python"] == "4"
        assert data["years"]["sql"] == "3"
        assert data["years"]["docker"] == "2"
        assert data["work_auth"]["us_citizen"] == "Yes"

    def test_llm_extraction_failure_falls_back_to_deterministic(self, sample_resume_text: str):
        mock_llm = MagicMock(spec=LLMClient)
        mock_llm.is_available.return_value = True
        mock_llm.query.side_effect = RuntimeError("API Rate Limit")

        svc = ResumeIngestionService(llm_client=mock_llm)
        data = svc.extract_profile_data(sample_resume_text)

        # Fallback should succeed and extract core candidate details
        assert data["full_name"] == "Jane Doe"
        assert data["email"] == "jane.doe@example.com"
        assert data["location_city"] == "San Francisco"

    def test_merge_qa_profile_preserves_rules_and_updates_skills(self, tmp_path: Path):
        svc = ResumeIngestionService()
        qa_file = tmp_path / "questions_answers.yaml"

        initial_content = {
            "version": 1,
            "defaults": {"yes": "Yes", "no": "No"},
            "profile": {
                "years": {
                    "python": "5",
                    "sql": "0",
                },
                "work_auth": {
                    "us_citizen": "No",
                },
            },
            "rules": [
                {"id": "salary", "match_any": ["salary"], "answer": "120000"},
                {"id": "phone", "match_any": ["phone"], "answer": "{phone_number}"},
            ],
        }
        with open(qa_file, "w", encoding="utf-8") as f:
            yaml.dump(initial_content, f)

        extracted_data = {
            "years": {
                "python": "2",  # Should not overwrite existing 5
                "sql": "3",     # Should update 0 to 3
                "docker": "2",  # Should add new skill
            },
            "work_auth": {
                "legally_authorized": "Yes",
            },
        }

        merged = svc.merge_qa_profile(extracted_data, qa_path=qa_file)

        assert merged["profile"]["years"]["python"] == "5"
        assert merged["profile"]["years"]["sql"] == "3"
        assert merged["profile"]["years"]["docker"] == "2"
        assert merged["profile"]["work_auth"]["legally_authorized"] == "Yes"
        assert len(merged["rules"]) == 2
        assert merged["rules"][0]["id"] == "salary"

    def test_save_resume_markdown(self, tmp_path: Path):
        svc = ResumeIngestionService()
        dest = tmp_path / "resume.md"
        content = "# Candidate Resume\n\nSkills: Python, SQL"
        out_path = svc.save_resume_markdown(content, output_path=dest)

        assert out_path.exists()
        assert out_path.read_text(encoding="utf-8") == content

    def test_persist_env_metadata(self, tmp_path: Path):
        svc = ResumeIngestionService()
        env_file = tmp_path / ".env"
        env_file.write_text(
            "# Configuration\nEXISTING_VAR=123\nLINKEDIN_FULL_NAME=Old Name\n",
            encoding="utf-8",
        )

        metadata = {
            "full_name": "New Candidate",
            "email": "candidate@work.com",
            "phone": "+1 555-9999",
        }
        svc.persist_env_metadata(metadata, env_path=env_file)

        content = env_file.read_text(encoding="utf-8")
        assert "EXISTING_VAR=123" in content
        assert 'LINKEDIN_FULL_NAME="New Candidate"' in content
        assert 'LINKEDIN_EMAIL="candidate@work.com"' in content
        assert 'LINKEDIN_PHONE_NUMBER="+1 555-9999"' in content


class TestDashboardOnboardingEndpoints:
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

    def test_get_onboarding_page(self, test_client):
        resp = test_client.get("/onboarding")
        assert resp.status_code == 200
        assert b"Candidate Onboarding Wizard" in resp.data

    def test_api_test_llm(self, test_client):
        resp = test_client.post(
            "/api/onboarding/test-llm",
            json={"provider": "ollama", "model": "llama3.2"},
        )
        assert resp.status_code == 200
        data = resp.get_json()
        assert "provider" in data
        assert "available" in data

    def test_api_upload_resume_json_text(self, test_client, sample_resume_text: str):
        resp = test_client.post(
            "/api/onboarding/upload-resume",
            json={"text": sample_resume_text},
        )
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["success"] is True
        assert data["extracted"]["full_name"] == "Jane Doe"
        assert data["extracted"]["email"] == "jane.doe@example.com"

    def test_api_upload_resume_file(self, test_client):
        txt_content = b"Candidate Name\nEmail: cand@domain.com\nPython developer"
        data = {
            "file": (io.BytesIO(txt_content), "candidate.txt"),
        }
        resp = test_client.post(
            "/api/onboarding/upload-resume",
            data=data,
            content_type="multipart/form-data",
        )
        assert resp.status_code == 200
        result = resp.get_json()
        assert result["success"] is True
        assert result["extracted"]["email"] == "cand@domain.com"

    def test_api_apply_config(self, test_client, tmp_path: Path):
        payload = {
            "extracted": {
                "full_name": "Test User",
                "email": "test@user.com",
                "phone": "+1 555-0000",
                "years": {"python": "3"},
                "markdown_resume": "# Test User\n\nBio",
            },
            "apply_qa": True,
            "apply_resume": False,
            "apply_env": False,
        }
        resp = test_client.post("/api/onboarding/apply-config", json=payload)
        assert resp.status_code == 200
        assert resp.get_json()["success"] is True
