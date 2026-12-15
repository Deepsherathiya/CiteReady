"""Deployment config checks that are cheap to forget."""

import json
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_pyproject_and_requirements_list_the_same_dependencies():
    """Vercel installs from pyproject.toml; local setup uses requirements.txt. They must agree."""
    deps = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["dependencies"]
    reqs = [l.strip() for l in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
            if l.strip() and not l.startswith("#")]
    assert sorted(deps) == sorted(reqs)


def test_entrypoint_points_at_the_app():
    cfg = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert cfg["tool"]["vercel"]["entrypoint"] == "api.index:app"
    assert "api/index.py" in json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))["functions"]


def test_only_front_end_files_are_public():
    public = {p.relative_to(ROOT / "public").as_posix() for p in (ROOT / "public").rglob("*") if p.is_file()}
    assert {"index.html", "styles.css", "app.js", "examples/index.json"} <= public
    assert not [p for p in public if re.search(r"\.(py|md|env|toml|txt)$", p)]


def test_secrets_never_uploaded():
    ignored = (ROOT / ".vercelignore").read_text(encoding="utf-8").splitlines()
    assert ".env" in ignored and ".venv" in ignored
