"""Multi-session candidate profile isolation and management service.

Supports isolating candidate profiles under .profiles/<profile_id>/ with independent
configurations, question-answer rules, resume files, and authentication cookies.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class ProfilePaths:
    """Encapsulates all filesystem paths associated with a candidate profile."""

    profile_id: str
    root_dir: Path
    config_path: Path
    qa_path: Path
    resume_path: Path
    cookies_path: Path
    env_path: Path
    results_dir: Path

    def exists(self) -> bool:
        """Returns True if the profile configuration file exists."""
        return self.config_path.exists()


class ProfileManager:
    """Manages candidate profiles and resolves isolated workspace configurations."""

    def __init__(
        self,
        profiles_root: str | Path = ".profiles",
        base_workspace: str | Path = ".",
    ) -> None:
        self.profiles_root = Path(profiles_root)
        self.base_workspace = Path(base_workspace)

    def get_profile_paths(self, profile_id: str = "default") -> ProfilePaths:
        """Resolves configuration, cookie, and resume paths for a specific profile ID."""
        clean_id = (profile_id or "default").strip()

        if clean_id in ("default", "", "root"):
            return ProfilePaths(
                profile_id="default",
                root_dir=self.base_workspace,
                config_path=self.base_workspace / "config.yaml",
                qa_path=self.base_workspace / "questions_answers.yaml",
                resume_path=self.base_workspace / "resume.md",
                cookies_path=self.base_workspace / ".auth" / "linkedin_cookies.json",
                env_path=self.base_workspace / ".env",
                results_dir=self.base_workspace / "results",
            )

        p_dir = self.profiles_root / clean_id
        return ProfilePaths(
            profile_id=clean_id,
            root_dir=p_dir,
            config_path=p_dir / "config.yaml",
            qa_path=p_dir / "questions_answers.yaml",
            resume_path=p_dir / "resume.md",
            cookies_path=p_dir / ".auth" / "linkedin_cookies.json",
            env_path=p_dir / ".env",
            results_dir=p_dir / "results",
        )

    def list_profiles(self) -> list[dict[str, Any]]:
        """Returns metadata for all available candidate profiles."""
        active_id = self.get_active_profile_id()
        profiles: list[dict[str, Any]] = []

        # 1. Default root profile
        default_paths = self.get_profile_paths("default")
        default_updated = None
        if default_paths.config_path.exists():
            default_updated = datetime.fromtimestamp(
                default_paths.config_path.stat().st_mtime
            ).isoformat()

        profiles.append({
            "profile_id": "default",
            "name": "Default Workspace",
            "is_active": (active_id == "default"),
            "config_exists": default_paths.config_path.exists(),
            "qa_exists": default_paths.qa_path.exists(),
            "resume_exists": default_paths.resume_path.exists(),
            "cookies_exist": default_paths.cookies_path.exists(),
            "updated_at": default_updated,
        })

        # 2. Profiles under .profiles/
        if self.profiles_root.exists():
            for folder in sorted(self.profiles_root.iterdir()):
                if folder.is_dir() and not folder.name.startswith("."):
                    pid = folder.name
                    paths = self.get_profile_paths(pid)
                    meta_file = folder / "metadata.json"
                    name = pid.replace("_", " ").title()
                    created_at = None

                    if meta_file.exists():
                        try:
                            with open(meta_file, encoding="utf-8") as f:
                                meta = json.load(f)
                                name = meta.get("name") or name
                                created_at = meta.get("created_at")
                        except Exception:
                            pass

                    updated_at = None
                    if paths.config_path.exists():
                        updated_at = datetime.fromtimestamp(
                            paths.config_path.stat().st_mtime
                        ).isoformat()

                    profiles.append({
                        "profile_id": pid,
                        "name": name,
                        "is_active": (active_id == pid),
                        "config_exists": paths.config_path.exists(),
                        "qa_exists": paths.qa_path.exists(),
                        "resume_exists": paths.resume_path.exists(),
                        "cookies_exist": paths.cookies_path.exists(),
                        "created_at": created_at,
                        "updated_at": updated_at,
                    })

        return profiles

    def create_profile(
        self,
        profile_id: str,
        name: str = "",
        seed_from: str = "default",
    ) -> ProfilePaths:
        """Initializes a new candidate profile directory with seed configurations."""
        clean_id = re.sub(r"[^a-zA-Z0-9_\-]", "_", profile_id.strip()).lower()
        if not clean_id or clean_id == "default":
            raise ValueError(f"Invalid profile_id: '{profile_id}'")

        paths = self.get_profile_paths(clean_id)
        if paths.root_dir.exists() and paths.config_path.exists():
            return paths

        paths.root_dir.mkdir(parents=True, exist_ok=True)
        paths.cookies_path.parent.mkdir(parents=True, exist_ok=True)
        paths.results_dir.mkdir(parents=True, exist_ok=True)

        seed_paths = self.get_profile_paths(seed_from)

        # Clone config.yaml
        if seed_paths.config_path.exists():
            shutil.copy2(seed_paths.config_path, paths.config_path)
        elif (self.base_workspace / "config.example.yaml").exists():
            shutil.copy2(self.base_workspace / "config.example.yaml", paths.config_path)
        else:
            paths.config_path.write_text("positions: ['Software Engineer']\nlocations: ['Remote']\n", encoding="utf-8")

        # Clone questions_answers.yaml
        if seed_paths.qa_path.exists():
            shutil.copy2(seed_paths.qa_path, paths.qa_path)
        elif (self.base_workspace / "questions_answers.example.yaml").exists():
            shutil.copy2(self.base_workspace / "questions_answers.example.yaml", paths.qa_path)

        # Clone or create resume.md
        if seed_paths.resume_path.exists():
            shutil.copy2(seed_paths.resume_path, paths.resume_path)
        else:
            display_name = name or clean_id.replace("_", " ").title()
            paths.resume_path.write_text(f"# {display_name}\n\nCandidate Profile\n", encoding="utf-8")

        # Save metadata.json
        meta = {
            "profile_id": clean_id,
            "name": name or clean_id.replace("_", " ").title(),
            "created_at": datetime.now().isoformat(),
            "seed_from": seed_from,
        }
        with open(paths.root_dir / "metadata.json", "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=2)

        return paths

    def get_active_profile_id(self) -> str:
        """Reads the currently active profile identifier from disk."""
        active_marker = self.profiles_root / ".active_profile"
        if active_marker.exists():
            try:
                active_id = active_marker.read_text(encoding="utf-8").strip()
                if active_id:
                    return active_id
            except Exception:
                pass
        return "default"

    def set_active_profile_id(self, profile_id: str) -> None:
        """Sets and persists the active profile identifier."""
        clean_id = (profile_id or "default").strip()
        self.profiles_root.mkdir(parents=True, exist_ok=True)
        active_marker = self.profiles_root / ".active_profile"
        active_marker.write_text(clean_id, encoding="utf-8")
