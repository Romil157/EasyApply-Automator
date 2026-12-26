"""Zero-Friction Candidate Onboarding and Resume Auto-Configuration Service.

Extracts candidate metadata, contact info, skill years, and structured markdown from
raw resumes (PDF, DOCX, TXT, Markdown) and automatically configures resume.md,
questions_answers.yaml, and profile environment settings.
"""

from __future__ import annotations

import io
import json
import logging
import re
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

import yaml

from easy_apply_automator.qa.llm_client import LLMClient

logger = logging.getLogger(__name__)

STANDARD_SKILL_KEYS = [
    "overall_software",
    "ai_ml",
    "machine_learning",
    "deep_learning",
    "nlp",
    "llm_genai",
    "data_science",
    "data_engineering",
    "data_analysis",
    "data_scraping",
    "data_cleaning",
    "python",
    "sql",
    "backend",
    "frontend",
    "fullstack",
    "web_development",
    "html_css",
    "javascript",
    "nodejs",
    "react",
    "flask",
    "fastapi",
    "rest_apis",
    "git",
    "cybersecurity",
    "siem",
    "automation",
    "testing_qa",
    "technical_support",
    "networks",
    "excel",
    "linux",
    "docker",
    "leadership",
]


class ResumeIngestionService:
    """Extracts, parses, and persists candidate profile data from resumes."""

    def __init__(self, llm_client: LLMClient | None = None) -> None:
        self.llm_client = llm_client

    def extract_text_from_file(
        self,
        file_path: str | Path | None = None,
        content_bytes: bytes | None = None,
        filename: str = "",
    ) -> str:
        """Extracts plain text cleanly from PDF, DOCX, Markdown, or Text content."""
        raw_bytes: bytes = b""
        effective_name = filename or ""

        if content_bytes is not None:
            raw_bytes = content_bytes
        elif file_path is not None:
            p = Path(file_path)
            if not p.exists():
                raise FileNotFoundError(f"Resume file not found: {file_path}")
            effective_name = effective_name or p.name
            raw_bytes = p.read_bytes()
        else:
            raise ValueError("Either file_path or content_bytes must be provided")

        lower_name = effective_name.lower()

        # Check for PDF
        if lower_name.endswith(".pdf") or raw_bytes.startswith(b"%PDF"):
            return self._extract_pdf_text(raw_bytes)

        # Check for DOCX (zip format containing word/document.xml)
        if lower_name.endswith(".docx") or raw_bytes.startswith(b"PK\x03\x04"):
            docx_text = self._extract_docx_text(raw_bytes)
            if docx_text:
                return docx_text

        # Fallback to UTF-8 / text decoding
        for encoding in ("utf-8", "utf-8-sig", "latin-1", "cp1252"):
            try:
                return raw_bytes.decode(encoding).strip()
            except UnicodeDecodeError:
                continue

        return raw_bytes.decode("utf-8", errors="ignore").strip()

    def _extract_pdf_text(self, raw_bytes: bytes) -> str:
        """Extracts text from PDF bytes using pypdf."""
        try:
            import pypdf

            reader = pypdf.PdfReader(io.BytesIO(raw_bytes))
            pages_text = []
            for page in reader.pages:
                text = page.extract_text()
                if text:
                    pages_text.append(text)
            return "\n\n".join(pages_text).strip()
        except Exception as exc:
            logger.warning(f"pypdf extraction failed or not available: {exc}")
            # Fallback string extraction for minimal PDF text streams
            text_chunks = re.findall(rb"\((.*?)\)Tj", raw_bytes)
            if text_chunks:
                return " ".join(c.decode("utf-8", errors="ignore") for c in text_chunks).strip()
            return raw_bytes.decode("utf-8", errors="ignore").strip()

    def _extract_docx_text(self, raw_bytes: bytes) -> str:
        """Extracts text from DOCX bytes using pure-Python zipfile and xml parsing."""
        try:
            with zipfile.ZipFile(io.BytesIO(raw_bytes)) as docx_zip:
                if "word/document.xml" not in docx_zip.namelist():
                    return ""
                xml_content = docx_zip.read("word/document.xml")
                root = ET.fromstring(xml_content)
                # In WordProcessingML, text nodes are under the w namespace, tag 't'
                texts: list[str] = []
                for elem in root.iter():
                    if elem.tag.endswith("}t") or elem.tag == "t":
                        if elem.text:
                            texts.append(elem.text)
                    elif elem.tag.endswith("}p") or elem.tag == "p":
                        texts.append("\n")
                raw_extracted = "".join(texts)
                # Clean up repeated blank lines
                return re.sub(r"\n{3,}", "\n\n", raw_extracted).strip()
        except Exception as exc:
            logger.warning(f"DOCX extraction error: {exc}")
            return ""

    def extract_profile_data(
        self, raw_text: str, llm_client: LLMClient | None = None
    ) -> dict[str, Any]:
        """Extracts structured candidate metadata, skills, and resume markdown.

        Uses LLMClient if available and functional, otherwise gracefully falls back
        to deterministic regex and heuristic parsing.
        """
        active_llm = llm_client or self.llm_client

        if active_llm and active_llm.is_available():
            try:
                llm_result = self._extract_via_llm(raw_text, active_llm)
                if llm_result:
                    return llm_result
            except Exception as exc:
                logger.warning(f"LLM extraction failed, using deterministic fallback: {exc}")

        return self._deterministic_extract(raw_text)

    def _extract_via_llm(self, raw_text: str, llm_client: LLMClient) -> dict[str, Any] | None:
        """Prompts LLMClient to return strict JSON schema representing candidate profile."""
        prompt = (
            "Analyze the following resume and extract the candidate profile data into valid JSON.\n\n"
            "Resume Text:\n"
            "```\n"
            f"{raw_text[:6000]}\n"
            "```\n\n"
            "Output MUST be a single raw JSON object matching this schema exactly with no other text, no preamble, and no backticks:\n"
            "{\n"
            '  "full_name": "Full Name",\n'
            '  "first_name": "First Name",\n'
            '  "last_name": "Last Name",\n'
            '  "email": "candidate@example.com",\n'
            '  "phone": "+1 234 567 8900",\n'
            '  "location_city": "City",\n'
            '  "location_country": "Country",\n'
            '  "linkedin_url": "https://www.linkedin.com/in/...",\n'
            '  "github_url": "https://github.com/...",\n'
            '  "summary": "1-3 sentence professional summary",\n'
            '  "years": {\n'
            '    "python": "2",\n'
            '    "sql": "1",\n'
            '    "overall_software": "2"\n'
            "  },\n"
            '  "work_auth": {\n'
            '    "us_citizen": "No",\n'
            '    "require_sponsorship": "No",\n'
            '    "legally_authorized": "Yes"\n'
            "  },\n"
            '  "demographics": {\n'
            '    "gender": "Wish not to answer",\n'
            '    "race": "Wish not to answer"\n'
            "  },\n"
            '  "markdown_resume": "# Full Name\\n\\nProfessional summary and sections..."\n'
            "}"
        )
        response = llm_client.query(
            prompt,
            system_prompt="You are an expert HR data extraction engine. Output valid JSON only.",
            timeout_seconds=20.0,
        )
        if not response:
            return None

        clean_resp = response.strip()
        clean_resp = re.sub(r"^```(?:json)?\s*", "", clean_resp)
        clean_resp = re.sub(r"\s*```$", "", clean_resp).strip()

        # Find first { and last }
        start_idx = clean_resp.find("{")
        end_idx = clean_resp.rfind("}")
        if start_idx != -1 and end_idx != -1 and end_idx > start_idx:
            clean_resp = clean_resp[start_idx : end_idx + 1]

        data = json.loads(clean_resp)
        if not isinstance(data, dict):
            return None

        # Ensure all standard keys exist
        return self._normalize_extracted_dict(data, raw_text)

    def _deterministic_extract(self, raw_text: str) -> dict[str, Any]:
        """High-precision regex and heuristic extraction fallback."""
        text = raw_text or ""
        lines = [line.strip() for line in text.splitlines() if line.strip()]

        # Extract Email
        email_match = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", text)
        email = email_match.group(0).strip() if email_match else ""

        # Extract Phone
        phone_match = re.search(
            r"(?:\+?\d{1,3}[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}|\+?\d{10,12}",
            text,
        )
        phone = phone_match.group(0).strip() if phone_match else ""

        # Extract LinkedIn URL
        linkedin_match = re.search(
            r"https?://(?:www\.)?linkedin\.com/in/[\w-]+/?", text, re.IGNORECASE
        )
        linkedin_url = linkedin_match.group(0).strip() if linkedin_match else ""

        # Extract GitHub URL
        github_match = re.search(
            r"https?://(?:www\.)?github\.com/[\w-]+/?", text, re.IGNORECASE
        )
        github_url = github_match.group(0).strip() if github_match else ""

        # Extract Name from top lines
        full_name = ""
        for line in lines[:5]:
            clean_line = re.sub(r"[#*]", "", line).strip()
            if (
                clean_line
                and not any(k in clean_line.lower() for k in ["http", "@", "phone", "email", "resume", "cv"])
                and len(clean_line.split()) in (2, 3, 4)
            ):
                full_name = clean_line
                break
        if not full_name and lines:
            full_name = re.sub(r"[#*]", "", lines[0]).strip()

        name_parts = full_name.split()
        first_name = name_parts[0] if name_parts else ""
        last_name = " ".join(name_parts[1:]) if len(name_parts) > 1 else ""

        # Extract Location heuristic
        location_city = ""
        location_country = ""
        city_match = re.search(
            r"(?:Location|Address|Based in)?[:\s]*([A-Za-z\s]+),\s*([A-Za-z\s]+)", text
        )
        if city_match:
            cand_city = city_match.group(1).strip()
            cand_country = city_match.group(2).strip()
            if len(cand_city) < 30 and len(cand_country) < 30:
                location_city = cand_city
                location_country = cand_country

        # Extract Skill Years
        years: dict[str, str] = {}
        text_lower = text.lower()
        for skill in STANDARD_SKILL_KEYS:
            display_skill = skill.replace("_", " ")
            if display_skill in text_lower or skill in text_lower:
                # Attempt to find experience count adjacent to skill
                pattern = rf"(?:(\d+(?:\.\d+)?)\s*\+?\s*(?:years?|yrs?)\s*(?:of)?\s*(?:experience\s*(?:in|with)?)?\s*{re.escape(display_skill)}|{re.escape(display_skill)}\s*[:\-\(]\s*(\d+(?:\.\d+)?)\s*(?:years?|yrs?))"
                match = re.search(pattern, text_lower)
                if match:
                    val = match.group(1) or match.group(2) or "1"
                    years[skill] = str(round(float(val)))
                else:
                    years[skill] = "1"
            else:
                years[skill] = "0"

        # Construct structured markdown resume if not present
        markdown_resume = (
            f"# {full_name}\n\n"
            f"**Location:** {location_city or 'Candidate Location'}\n"
            f"**Email:** {email}\n"
            f"**Phone:** {phone}\n"
            f"**Profiles:** [LinkedIn]({linkedin_url}) | [GitHub]({github_url})\n\n"
            "---\n\n"
            "## Summary\n"
            "Extracted candidate background from resume.\n\n"
            "## Content\n"
            f"{text}\n"
        )

        return {
            "full_name": full_name,
            "first_name": first_name,
            "last_name": last_name,
            "email": email,
            "phone": phone,
            "location_city": location_city,
            "location_country": location_country,
            "linkedin_url": linkedin_url,
            "github_url": github_url,
            "summary": f"Professional profile for {full_name}.",
            "years": years,
            "work_auth": {
                "us_citizen": "No",
                "require_sponsorship": "No",
                "legally_authorized": "Yes",
            },
            "demographics": {
                "gender": "Wish not to answer",
                "race": "Wish not to answer",
            },
            "markdown_resume": markdown_resume,
        }

    def _normalize_extracted_dict(
        self, data: dict[str, Any], original_raw_text: str
    ) -> dict[str, Any]:
        """Ensures all expected schema fields and skills are populated with safe defaults."""
        full_name = str(data.get("full_name") or "").strip()
        first_name = str(data.get("first_name") or "").strip()
        last_name = str(data.get("last_name") or "").strip()

        if full_name and not first_name:
            parts = full_name.split()
            first_name = parts[0]
            last_name = " ".join(parts[1:]) if len(parts) > 1 else ""

        raw_years = data.get("years")
        extracted_years: dict[str, Any] = dict(raw_years) if isinstance(raw_years, dict) else {}
        years_normalized: dict[str, str] = {}
        for skill in STANDARD_SKILL_KEYS:
            val = extracted_years.get(skill) or extracted_years.get(skill.replace("_", " "))
            if val is not None:
                years_normalized[skill] = str(val).strip()
            elif skill in original_raw_text.lower():
                years_normalized[skill] = "1"
            else:
                years_normalized[skill] = "0"

        raw_auth = data.get("work_auth")
        work_auth: dict[str, Any] = dict(raw_auth) if isinstance(raw_auth, dict) else {}

        raw_demo = data.get("demographics")
        demographics: dict[str, Any] = dict(raw_demo) if isinstance(raw_demo, dict) else {}

        md_resume = str(data.get("markdown_resume") or "").strip()
        if not md_resume or len(md_resume) < 30:
            md_resume = (
                f"# {full_name or 'Candidate'}\n\n"
                f"**Email:** {data.get('email', '')}\n"
                f"**Phone:** {data.get('phone', '')}\n\n"
                f"{original_raw_text}\n"
            )

        return {
            "full_name": full_name,
            "first_name": first_name,
            "last_name": last_name,
            "email": str(data.get("email") or "").strip(),
            "phone": str(data.get("phone") or "").strip(),
            "location_city": str(data.get("location_city") or "").strip(),
            "location_country": str(data.get("location_country") or "").strip(),
            "linkedin_url": str(data.get("linkedin_url") or "").strip(),
            "github_url": str(data.get("github_url") or "").strip(),
            "summary": str(data.get("summary") or "").strip(),
            "years": years_normalized,
            "work_auth": {
                "us_citizen": str(work_auth.get("us_citizen", "No")),
                "require_sponsorship": str(work_auth.get("require_sponsorship", "No")),
                "legally_authorized": str(work_auth.get("legally_authorized", "Yes")),
            },
            "demographics": {
                "gender": str(demographics.get("gender", "Wish not to answer")),
                "race": str(demographics.get("race", "Wish not to answer")),
            },
            "markdown_resume": md_resume,
        }

    def merge_qa_profile(
        self,
        extracted_data: dict[str, Any],
        qa_path: str | Path = "questions_answers.yaml",
        example_path: str | Path = "questions_answers.example.yaml",
    ) -> dict[str, Any]:
        """Safely merges extracted skills and candidate profile into questions_answers.yaml.

        Preserves all existing deterministic rules and rule IDs without deletion.
        """
        target_path = Path(qa_path)
        base_data: dict[str, Any] = {}

        if target_path.exists():
            with open(target_path, encoding="utf-8") as f:
                loaded = yaml.safe_load(f)
                if isinstance(loaded, dict):
                    base_data = loaded
        elif Path(example_path).exists():
            with open(example_path, encoding="utf-8") as f:
                loaded = yaml.safe_load(f)
                if isinstance(loaded, dict):
                    base_data = loaded

        if not base_data:
            base_data = {"version": 1, "defaults": {}, "profile": {}, "rules": []}

        profile = base_data.setdefault("profile", {})
        existing_years = profile.setdefault("years", {})
        extracted_years = extracted_data.get("years", {})

        for skill, years_val in extracted_years.items():
            # If skill not set or is "0", update to extracted value if higher
            curr = str(existing_years.get(skill, "0")).strip()
            if curr in ("0", "") and str(years_val).strip() not in ("0", ""):
                existing_years[skill] = str(years_val).strip()
            elif skill not in existing_years:
                existing_years[skill] = str(years_val).strip()

        # Update work authorization if present
        if "work_auth" in extracted_data:
            work_auth = profile.setdefault("work_auth", {})
            for k, v in extracted_data["work_auth"].items():
                if v and not work_auth.get(k):
                    work_auth[k] = v

        # Update demographics if present
        if "demographics" in extracted_data:
            demographics = profile.setdefault("demographics", {})
            for k, v in extracted_data["demographics"].items():
                if v and not demographics.get(k):
                    demographics[k] = v

        # Atomically write to destination
        target_path.parent.mkdir(parents=True, exist_ok=True)
        temp_file = target_path.with_suffix(".tmp")
        with open(temp_file, "w", encoding="utf-8") as f:
            yaml.dump(base_data, f, sort_keys=False, allow_unicode=True)
        temp_file.replace(target_path)

        return base_data

    def save_resume_markdown(
        self, markdown_text: str, output_path: str | Path = "resume.md"
    ) -> Path:
        """Atomically saves the structured resume markdown to disk."""
        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        temp_file = target.with_suffix(".tmp")
        temp_file.write_text(markdown_text, encoding="utf-8")
        temp_file.replace(target)
        return target

    def persist_env_metadata(
        self, metadata: dict[str, Any], env_path: str | Path = ".env"
    ) -> None:
        """Updates environment file with candidate PII without corrupting existing keys."""
        target = Path(env_path)
        existing_lines: list[str] = []
        if target.exists():
            existing_lines = target.read_text(encoding="utf-8").splitlines()

        key_mappings = {
            "full_name": "LINKEDIN_FULL_NAME",
            "first_name": "LINKEDIN_FIRST_NAME",
            "last_name": "LINKEDIN_LAST_NAME",
            "email": "LINKEDIN_EMAIL",
            "phone": "LINKEDIN_PHONE_NUMBER",
            "location_city": "LINKEDIN_LOCATION_CITY",
            "location_country": "LINKEDIN_LOCATION_COUNTRY",
            "linkedin_url": "LINKEDIN_PROFILE_URL",
            "github_url": "LINKEDIN_GITHUB_URL",
        }

        updated_keys: set[str] = set()
        new_lines: list[str] = []

        for line in existing_lines:
            stripped = line.strip()
            if stripped.startswith("#") or "=" not in stripped:
                new_lines.append(line)
                continue

            k, _, _ = line.partition("=")
            env_key = k.strip()

            matched_meta_key = None
            for meta_k, mapped_env_k in key_mappings.items():
                if mapped_env_k == env_key:
                    matched_meta_key = meta_k
                    break

            if matched_meta_key and metadata.get(matched_meta_key):
                val = str(metadata[matched_meta_key]).strip()
                new_lines.append(f'{env_key}="{val}"')
                updated_keys.add(env_key)
            else:
                new_lines.append(line)

        # Append missing keys
        for meta_k, mapped_env_k in key_mappings.items():
            if mapped_env_k not in updated_keys and metadata.get(meta_k):
                val = str(metadata[meta_k]).strip()
                new_lines.append(f'{mapped_env_k}="{val}"')

        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=target.parent, delete=False) as tf:
            tf.write("\n".join(new_lines) + "\n")
            temp_name = tf.name

        Path(temp_name).replace(target)
