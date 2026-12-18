"""The uv setup: every package the live stack imports is in pyproject.toml, and ops/bin/arena-python
picks the project .venv, else the fallback interpreter."""

import ast
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCAL_PACKAGES = {"arena", "runner", "web", "tools", "tests", "factions", "match", "live", "scripts", "ops"}
# Import name -> distribution name, where they differ.
DISTRIBUTION_NAMES = {"multipart": "python-multipart"}


def requirement_name(requirement: str) -> str:
    return re.split(r"[\[<>=!~ ;]", requirement, maxsplit=1)[0].lower()


def third_party_imports(folder: Path) -> set[str]:
    names: set[str] = set()
    for path in folder.rglob("*.py"):
        if "tests" in path.parts:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names |= {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names.add(node.module.split(".")[0])
    repo_modules = {path.stem for path in ROOT.glob("*/**/*.py") if ".venv" not in path.parts}
    local = LOCAL_PACKAGES | repo_modules
    return {name for name in names if name not in sys.stdlib_module_names and name not in local and not name.startswith("_")}


def test_the_live_stack_imports_only_packages_in_the_web_group():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())
    web_group = {requirement_name(requirement) for requirement in project["dependency-groups"]["web"]}
    imported = set().union(*(third_party_imports(ROOT / folder) for folder in ("web", "runner", "arena")))
    missing = {DISTRIBUTION_NAMES.get(name, name) for name in imported} - web_group
    assert not missing, f"add to [dependency-groups] web in pyproject.toml: {sorted(missing)}"
    assert project["project"]["dependencies"] == []  # the bot SDK stays stdlib only
    assert (ROOT / "uv.lock").is_file()


def run_arena_python(root: Path, **environment: str) -> subprocess.CompletedProcess[str]:
    script = root / "ops" / "bin" / "arena-python"
    return subprocess.run([str(script)], capture_output=True, text=True, timeout=30, env={**os.environ, **environment})


def test_arena_python_picks_the_venv_else_the_fallback(tmp_path):
    (tmp_path / "ops" / "bin").mkdir(parents=True)
    shutil.copy2(ROOT / "ops" / "bin" / "arena-python", tmp_path / "ops" / "bin" / "arena-python")
    without_venv = run_arena_python(tmp_path, ARENA_PYTHON_FALLBACK="/old/python")
    assert without_venv.stdout.strip() == "/old/python" and "uv sync" in without_venv.stderr

    (tmp_path / ".venv" / "bin").mkdir(parents=True)
    venv_python = tmp_path / ".venv" / "bin" / "python"
    venv_python.write_text("#!/bin/sh\nexit 0\n")  # a stand-in whose `-c "import fastapi, ..."` check passes
    venv_python.chmod(0o755)
    assert run_arena_python(tmp_path).stdout.strip() == str(venv_python)
    assert run_arena_python(tmp_path, ARENA_USE_VENV="0", ARENA_PYTHON_FALLBACK="/old/python").stdout.strip() == "/old/python"

    venv_python.write_text("#!/bin/sh\nexit 1\n")  # a venv without the stack's packages
    assert run_arena_python(tmp_path, ARENA_PYTHON_FALLBACK="/old/python").stdout.strip() == "/old/python"
