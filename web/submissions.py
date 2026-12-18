"""Bot upload rules: frozen dataclasses, pure functions. No disk, no clock, no globals.

`validate_bot_zip` turns upload bytes into a `Verdict`; `validate_bot_py` does the
same for a single pasted or uploaded `strategy.py` by wrapping it in a one-file zip
(`wrap_bot_py`), so both paths share every check. `rate_decision` turns a
team's recent attempt times into allow/deny. The disk side lives in
`web.submit_store`.
"""

from __future__ import annotations

import ast
import hashlib
import io
import posixpath
import stat
import zipfile
from dataclasses import dataclass
from typing import Any, Iterable, Literal, Mapping

from arena.bot_file import BOT_FILE, BOT_FILES
from arena.restrict import is_blocked_module

Status = Literal["accepted", "rejected"]

# The runner loads strategy.py; an old general.py is still accepted and stored as strategy.py.
RUNNER_ENTRY = BOT_FILE


@dataclass(frozen=True)
class SubmitPolicy:
    max_zip_bytes: int = 2 * 1024 * 1024
    max_file_bytes: int = 1024 * 1024
    max_unpacked_bytes: int = 8 * 1024 * 1024
    max_files: int = 64
    max_path_len: int = 120
    extensions: frozenset[str] = frozenset({".py", ".md", ".json", ".toml", ".txt"})
    entries: tuple[str, ...] = BOT_FILES
    rate_max: int = 6
    rate_window_s: float = 60.0


DEFAULT_POLICY = SubmitPolicy()


@dataclass(frozen=True)
class BotFile:
    path: str
    data: bytes

    @property
    def size(self) -> int:
        return len(self.data)


@dataclass(frozen=True)
class Verdict:
    ok: bool
    errors: tuple[str, ...] = ()
    files: tuple[BotFile, ...] = ()
    entry: str | None = None


@dataclass(frozen=True)
class Submission:
    """One manifest row. `files` are bot-relative paths inside the upload."""

    id: str
    team: str
    time: str
    hash: str
    size: int
    files: tuple[str, ...]
    status: Status
    errors: tuple[str, ...] = ()
    entry: str | None = None
    uploaded_by: str = ""  # the person's name sent with the upload ("" when none was given)


@dataclass(frozen=True)
class RateDecision:
    allowed: bool
    retry_after: float
    history: tuple[float, ...]


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def submission_id(stamp: str, digest: str) -> str:
    return f"{stamp}-{digest}"


def rate_decision(history: Iterable[float], now: float, policy: SubmitPolicy = DEFAULT_POLICY) -> RateDecision:
    """Sliding window. Denied attempts are not recorded, so waiting always recovers."""
    recent = tuple(moment for moment in history if now - moment < policy.rate_window_s)
    if len(recent) >= policy.rate_max:
        retry_after_s = policy.rate_window_s - (now - min(recent))
        return RateDecision(False, max(retry_after_s, 0.0), recent)
    return RateDecision(True, 0.0, recent + (now,))


def is_symlink(member: zipfile.ZipInfo) -> bool:
    return stat.S_ISLNK(member.external_attr >> 16)


def is_special_mode(member: zipfile.ZipInfo) -> bool:
    mode = member.external_attr >> 16
    kind = stat.S_IFMT(mode)
    return kind != 0 and kind not in (stat.S_IFREG, stat.S_IFDIR)


def path_problem(name: str, policy: SubmitPolicy = DEFAULT_POLICY) -> str | None:
    """Why this member name is unsafe, or None."""
    if not name or "\0" in name:
        return "empty or NUL in file name"
    if "\\" in name:
        return f"backslash in path: {name!r}"
    if name.startswith("/") or (len(name) > 1 and name[1] == ":"):
        return f"absolute path: {name!r}"
    parts = name.rstrip("/").split("/")
    if any(p in ("..", "") for p in parts):
        return f"path traversal or empty segment: {name!r}"
    if any(p.startswith(".") for p in parts):
        return f"hidden file or folder not allowed: {name!r}"
    if len(name) > policy.max_path_len:
        return f"path too long: {name[:40]!r}…"
    if posixpath.normpath(name) != name.rstrip("/"):
        return f"non-canonical path: {name!r}"
    return None


def stripped_root(paths: tuple[str, ...], entries: tuple[str, ...]) -> tuple[str, ...]:
    """A zipped folder (`bot/strategy.py`) is accepted: drop one shared top folder
    unless an entry file already sits at the root."""
    if not paths or any(p in entries for p in paths):
        return paths
    top_folders = {p.split("/", 1)[0] for p in paths}
    if len(top_folders) == 1 and all("/" in p for p in paths):
        return tuple(p.split("/", 1)[1] for p in paths)
    return paths


def is_archive_junk(name: str) -> bool:
    """Finder/Explorer droppings that every zipped folder carries."""
    parts = name.split("/")
    return parts[0] == "__MACOSX" or parts[-1] in (".DS_Store", "Thumbs.db")


def syntax_error(path: str, data: bytes) -> str | None:
    try:
        ast.parse(data.decode("utf-8-sig"), filename=path)
    except UnicodeDecodeError:
        return f"{path}: not valid UTF-8"
    except SyntaxError as error:
        return f"{path}:{error.lineno}: {error.msg}" if error.lineno else f"{path}: {error.msg}"
    except ValueError as error:
        return f"{path}: cannot parse ({error})"
    except (RecursionError, MemoryError) as error:
        return f"{path}: cannot parse ({error.__class__.__name__})"
    return None


def member_errors(members: list[zipfile.ZipInfo], policy: SubmitPolicy) -> tuple[str, ...]:
    errors: list[str] = []
    seen_paths: set[str] = set()
    files = [m for m in members if not m.is_dir()]
    if len(files) > policy.max_files:
        errors.append(f"too many files ({len(files)} > {policy.max_files})")
    if sum(m.file_size for m in files) > policy.max_unpacked_bytes:
        errors.append(f"unpacked size over {policy.max_unpacked_bytes} bytes")
    for member in members:
        name = member.filename
        if is_symlink(member):
            errors.append(f"symlink not allowed: {name!r}")
            continue
        if is_special_mode(member):
            errors.append(f"special file not allowed: {name!r}")
            continue
        problem = path_problem(name, policy)
        if problem:
            errors.append(problem)
            continue
        if member.flag_bits & 0x1:
            errors.append(f"encrypted member: {name!r}")
            continue
        if member.is_dir():
            continue
        key = name.lower()
        if key in seen_paths:
            errors.append(f"duplicate path: {name!r}")
        seen_paths.add(key)
        extension = posixpath.splitext(name)[1].lower()
        if extension not in policy.extensions:
            errors.append(f"file type not allowed: {name!r} (allowed: {', '.join(sorted(policy.extensions))})")
        elif member.file_size > policy.max_file_bytes:
            errors.append(f"file too large: {name!r} ({member.file_size} > {policy.max_file_bytes})")
    return tuple(errors)


def read_member(archive: zipfile.ZipFile, member: zipfile.ZipInfo, limit_bytes: int) -> bytes | None:
    """Read at most `limit_bytes`; None if the real size exceeds it (lying header)."""
    with archive.open(member) as handle:
        data = handle.read(limit_bytes + 1)
    return None if len(data) > limit_bytes else data


def validate_bot_zip(raw: bytes, policy: SubmitPolicy = DEFAULT_POLICY) -> Verdict:
    """Never extracts to disk. Returns the vetted files in memory."""
    if not raw:
        return Verdict(False, ("empty upload",))
    if len(raw) > policy.max_zip_bytes:
        return Verdict(False, (f"zip too large ({len(raw)} > {policy.max_zip_bytes} bytes)",))
    try:
        archive = zipfile.ZipFile(io.BytesIO(raw))
    except (zipfile.BadZipFile, ValueError, OSError):
        return Verdict(False, ("not a valid zip file",))
    with archive:
        members = [m for m in archive.infolist() if not is_archive_junk(m.filename)]
        if not any(not m.is_dir() for m in members):
            return Verdict(False, ("zip has no files",))
        errors = member_errors(members, policy)
        if errors:
            return Verdict(False, errors)
        zip_paths = tuple(m.filename for m in members if not m.is_dir())
        bot_paths = dict(zip(zip_paths, stripped_root(zip_paths, policy.entries)))
        files: list[BotFile] = []
        budget_bytes = policy.max_unpacked_bytes
        for member in members:
            if member.is_dir():
                continue
            try:
                data = read_member(archive, member, min(policy.max_file_bytes, budget_bytes))
            except (zipfile.BadZipFile, RuntimeError, OSError, EOFError, NotImplementedError):
                return Verdict(False, (f"corrupt or unsupported member: {member.filename!r}",))
            if data is None:
                return Verdict(False, (f"file larger than its header says: {member.filename!r}",))
            budget_bytes -= len(data)
            files.append(BotFile(bot_paths[member.filename], data))
    files.sort(key=lambda bot_file: bot_file.path)
    entry = next((name for name in policy.entries if any(f.path == name for f in files)), None)
    problems = source_problems(tuple(files), entry, policy)
    if problems:
        return Verdict(False, problems, tuple(files), entry)
    return Verdict(True, (), with_runner_entry(tuple(files), entry), RUNNER_ENTRY)


def source_problems(files: tuple[BotFile, ...], entry: str | None, policy: SubmitPolicy) -> tuple[str, ...]:
    """A missing entry file and every .py that does not parse; if those pass, blocked imports
    and a missing act()."""
    missing_entry = () if entry is not None else (f"entry file missing: need {' or '.join(policy.entries)} at the top of the zip",)
    syntax_errors = tuple(error for f in files if f.path.endswith(".py") for error in [syntax_error(f.path, f.data)] if error)
    if missing_entry or syntax_errors or entry is None:
        return missing_entry + syntax_errors
    import_errors = tuple(error for f in files if f.path.endswith(".py") for error in blocked_import_errors(f.path, f.data))
    act_error = missing_act(entry, next(f.data for f in files if f.path == entry))
    return import_errors + ((act_error,) if act_error else ())


def imported_modules(tree: ast.AST) -> tuple[tuple[int, str], ...]:
    """(line, module) for every absolute import, including ``from a import b`` as ``a.b``."""
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend((node.lineno, alias.name) for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            found.append((node.lineno, node.module))
            found.extend((node.lineno, f"{node.module}.{alias.name}") for alias in node.names)
    return tuple(found)


def blocked_import_errors(path: str, data: bytes) -> tuple[str, ...]:
    """Imports the sandbox would refuse at match start (socket, subprocess, ...), said now."""
    tree = ast.parse(data.decode("utf-8-sig"), filename=path)
    errors: list[str] = []
    for line, module in imported_modules(tree):
        if is_blocked_module(module) and not any(f"{path}:{line}:" in error for error in errors):
            errors.append(f"{path}:{line}: import of {module!r} is not allowed (no network or subprocess; stdlib, arena and numpy only)")
    return tuple(errors)


def missing_act(path: str, data: bytes) -> str | None:
    """The runner calls `act(view)`; say so now rather than at match start."""
    tree = ast.parse(data.decode("utf-8-sig"), filename=path)
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == "act":
            return None
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, (ast.AnnAssign, ast.AugAssign)) else []
        if any(isinstance(target, ast.Name) and target.id == "act" for target in targets):
            return None
        if isinstance(node, (ast.Import, ast.ImportFrom)) and any((alias.asname or alias.name) == "act" for alias in node.names):
            return None
    return f"{path}: no top-level act(view) function; the runner calls act(view) every tick"


BOT_PY_STAMP = (1980, 1, 1, 0, 0, 0)


def wrap_bot_py(source: bytes, name: str = RUNNER_ENTRY) -> bytes:
    """A one-file zip holding `source` as strategy.py. Deterministic: same source, same bytes, same hash."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        member = zipfile.ZipInfo(name, date_time=BOT_PY_STAMP)
        member.external_attr = (stat.S_IFREG | 0o644) << 16
        member.compress_type = zipfile.ZIP_DEFLATED
        archive.writestr(member, source)
    return buffer.getvalue()


def validate_bot_py(source: bytes, policy: SubmitPolicy = DEFAULT_POLICY) -> Verdict:
    """A single strategy.py (paste, file field or raw body). Same checks as a zip holding just that file."""
    if not source.strip():
        return Verdict(False, ("empty upload: send the text of your strategy.py",))
    if len(source) > policy.max_file_bytes:
        return Verdict(False, (f"{RUNNER_ENTRY} too large ({len(source)} > {policy.max_file_bytes} bytes)",))
    return validate_bot_zip(wrap_bot_py(source), policy)


ZIP_MAGIC = (b"PK\x03\x04", b"PK\x05\x06")


def looks_like_zip(raw: bytes, filename: str | None = None) -> bool:
    """Zip by magic bytes or a .zip name; anything else is treated as a single strategy.py."""
    return raw.startswith(ZIP_MAGIC) or (filename or "").lower().endswith(".zip")


def with_runner_entry(files: tuple[BotFile, ...], entry: str | None) -> tuple[BotFile, ...]:
    """The bot is stored as strategy.py: an old general.py entry is renamed (a general.py beside a strategy.py stays)."""
    if entry is None or entry == RUNNER_ENTRY or any(f.path == RUNNER_ENTRY for f in files):
        return files
    renamed = (BotFile(RUNNER_ENTRY, f.data) if f.path == entry else f for f in files)
    return tuple(sorted(renamed, key=lambda f: f.path))


def submission_to_json(row: Submission) -> dict[str, Any]:
    return {
        "id": row.id,
        "team": row.team,
        "time": row.time,
        "hash": row.hash,
        "size": row.size,
        "files": list(row.files),
        "status": row.status,
        "errors": list(row.errors),
        "entry": row.entry,
        "uploaded_by": row.uploaded_by,
    }


def submission_from_json(raw: Mapping[str, Any]) -> Submission | None:
    try:
        return Submission(
            id=str(raw["id"]),
            team=str(raw["team"]),
            time=str(raw["time"]),
            hash=str(raw["hash"]),
            size=int(raw["size"]),
            files=tuple(str(f) for f in raw.get("files") or ()),
            status="accepted" if raw.get("status") == "accepted" else "rejected",
            errors=tuple(str(e) for e in raw.get("errors") or ()),
            entry=str(raw["entry"]) if raw.get("entry") else None,
            uploaded_by=str(raw.get("uploaded_by") or ""),
        )
    except (KeyError, TypeError, ValueError):
        return None


def visible_submissions(rows: Iterable[Submission], *, role: str, slug: str, team: str | None = None) -> tuple[Submission, ...]:
    """Teams see only their own rows. Spectator and admin see all (optionally one team). Newest first."""
    if role == "team":
        picked = [r for r in rows if r.team == slug]
    elif role in ("spectator", "admin"):
        picked = [r for r in rows if team is None or r.team == team]
    else:
        picked = []
    return tuple(sorted(picked, key=lambda r: (r.time, r.id), reverse=True))


def reject_text(row: Submission) -> str:
    return "; ".join(row.errors[:3]) or "upload rejected"


def accept_text(row: Submission) -> str:
    return f"bot upload accepted: {row.id[:24]}… ({len(row.files)} files)"
