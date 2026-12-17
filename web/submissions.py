"""Bot upload rules: frozen dataclasses, pure functions. No disk, no clock, no globals.

`validate_bot_zip` turns upload bytes into a `Verdict`; `validate_bot_py` does the
same for a single pasted or uploaded `general.py` by wrapping it in a one-file zip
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

Status = Literal["accepted", "rejected"]

# The runner loads general.py (PR #3/#4); the workshop template calls it strategy.py.
RUNNER_ENTRY = "general.py"


@dataclass(frozen=True)
class SubmitPolicy:
    max_zip_bytes: int = 2 * 1024 * 1024
    max_file_bytes: int = 1024 * 1024
    max_unpacked_bytes: int = 8 * 1024 * 1024
    max_files: int = 64
    max_path_len: int = 120
    extensions: frozenset[str] = frozenset({".py", ".md", ".json", ".toml", ".txt"})
    entries: tuple[str, ...] = ("general.py", "strategy.py")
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
    recent = tuple(t for t in history if now - t < policy.rate_window_s)
    if len(recent) >= policy.rate_max:
        retry = policy.rate_window_s - (now - min(recent))
        return RateDecision(False, max(retry, 0.0), recent)
    return RateDecision(True, 0.0, recent + (now,))


def is_symlink(info: zipfile.ZipInfo) -> bool:
    return stat.S_ISLNK(info.external_attr >> 16)


def is_special_mode(info: zipfile.ZipInfo) -> bool:
    mode = info.external_attr >> 16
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
    """A zipped folder (`bot/general.py`) is accepted: drop one shared top folder
    unless an entry file already sits at the root."""
    if not paths or any(p in entries for p in paths):
        return paths
    tops = {p.split("/", 1)[0] for p in paths}
    if len(tops) == 1 and all("/" in p for p in paths):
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
    except SyntaxError as exc:
        return f"{path}:{exc.lineno}: {exc.msg}" if exc.lineno else f"{path}: {exc.msg}"
    except ValueError as exc:
        return f"{path}: cannot parse ({exc})"
    except (RecursionError, MemoryError) as exc:
        return f"{path}: cannot parse ({exc.__class__.__name__})"
    return None


def _member_errors(infos: list[zipfile.ZipInfo], policy: SubmitPolicy) -> tuple[str, ...]:
    errors: list[str] = []
    seen: set[str] = set()
    files = [i for i in infos if not i.is_dir()]
    if len(files) > policy.max_files:
        errors.append(f"too many files ({len(files)} > {policy.max_files})")
    if sum(i.file_size for i in files) > policy.max_unpacked_bytes:
        errors.append(f"unpacked size over {policy.max_unpacked_bytes} bytes")
    for info in infos:
        name = info.filename
        if is_symlink(info):
            errors.append(f"symlink not allowed: {name!r}")
            continue
        if is_special_mode(info):
            errors.append(f"special file not allowed: {name!r}")
            continue
        problem = path_problem(name, policy)
        if problem:
            errors.append(problem)
            continue
        if info.flag_bits & 0x1:
            errors.append(f"encrypted member: {name!r}")
            continue
        if info.is_dir():
            continue
        key = name.lower()
        if key in seen:
            errors.append(f"duplicate path: {name!r}")
        seen.add(key)
        ext = posixpath.splitext(name)[1].lower()
        if ext not in policy.extensions:
            errors.append(f"file type not allowed: {name!r} (allowed: {', '.join(sorted(policy.extensions))})")
        elif info.file_size > policy.max_file_bytes:
            errors.append(f"file too large: {name!r} ({info.file_size} > {policy.max_file_bytes})")
    return tuple(errors)


def _read_member(zf: zipfile.ZipFile, info: zipfile.ZipInfo, limit: int) -> bytes | None:
    """Read at most `limit` bytes; None if the real size exceeds it (lying header)."""
    with zf.open(info) as handle:
        data = handle.read(limit + 1)
    return None if len(data) > limit else data


def validate_bot_zip(raw: bytes, policy: SubmitPolicy = DEFAULT_POLICY) -> Verdict:
    """Never extracts to disk. Returns the vetted files in memory."""
    if not raw:
        return Verdict(False, ("empty upload",))
    if len(raw) > policy.max_zip_bytes:
        return Verdict(False, (f"zip too large ({len(raw)} > {policy.max_zip_bytes} bytes)",))
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw))
    except (zipfile.BadZipFile, ValueError, OSError):
        return Verdict(False, ("not a valid zip file",))
    with zf:
        infos = [i for i in zf.infolist() if not is_archive_junk(i.filename)]
        if not any(not i.is_dir() for i in infos):
            return Verdict(False, ("zip has no files",))
        errors = _member_errors(infos, policy)
        if errors:
            return Verdict(False, errors)
        raw_paths = tuple(i.filename for i in infos if not i.is_dir())
        final_paths = stripped_root(raw_paths, policy.entries)
        rename = dict(zip(raw_paths, final_paths))
        files: list[BotFile] = []
        budget = policy.max_unpacked_bytes
        for info in infos:
            if info.is_dir():
                continue
            try:
                data = _read_member(zf, info, min(policy.max_file_bytes, budget))
            except (zipfile.BadZipFile, RuntimeError, OSError, EOFError, NotImplementedError):
                return Verdict(False, (f"corrupt or unsupported member: {info.filename!r}",))
            if data is None:
                return Verdict(False, (f"file larger than its header says: {info.filename!r}",))
            budget -= len(data)
            files.append(BotFile(rename[info.filename], data))
    files.sort(key=lambda f: f.path)
    entry = next((e for e in policy.entries if any(f.path == e for f in files)), None)
    problems: list[str] = []
    if entry is None:
        problems.append(f"entry file missing: need {' or '.join(policy.entries)} at the top of the zip")
    problems.extend(e for f in files if f.path.endswith(".py") for e in [syntax_error(f.path, f.data)] if e)
    if entry is not None and not problems:
        problems.extend(e for e in [missing_act(entry, next(f.data for f in files if f.path == entry))] if e)
    if problems:
        return Verdict(False, tuple(problems), tuple(files), entry)
    return Verdict(True, (), with_runner_entry(tuple(files), entry), entry)


def missing_act(path: str, data: bytes) -> str | None:
    """The runner calls `act(view)`; say so now rather than at match start."""
    tree = ast.parse(data.decode("utf-8-sig"), filename=path)
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == "act":
            return None
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, (ast.AnnAssign, ast.AugAssign)) else []
        if any(isinstance(t, ast.Name) and t.id == "act" for t in targets):
            return None
        if isinstance(node, (ast.Import, ast.ImportFrom)) and any((a.asname or a.name) == "act" for a in node.names):
            return None
    return f"{path}: no top-level act(view) function; the runner calls act(view) every tick"


BOT_PY_STAMP = (1980, 1, 1, 0, 0, 0)


def wrap_bot_py(source: bytes, name: str = RUNNER_ENTRY) -> bytes:
    """A one-file zip holding `source` as general.py. Deterministic: same source, same bytes, same hash."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        info = zipfile.ZipInfo(name, date_time=BOT_PY_STAMP)
        info.external_attr = (stat.S_IFREG | 0o644) << 16
        info.compress_type = zipfile.ZIP_DEFLATED
        zf.writestr(info, source)
    return buf.getvalue()


def validate_bot_py(source: bytes, policy: SubmitPolicy = DEFAULT_POLICY) -> Verdict:
    """A single general.py (paste, file field or raw body). Same checks as a zip holding just that file."""
    if not source.strip():
        return Verdict(False, ("empty upload: send the text of your general.py",))
    if len(source) > policy.max_file_bytes:
        return Verdict(False, (f"general.py too large ({len(source)} > {policy.max_file_bytes} bytes)",))
    return validate_bot_zip(wrap_bot_py(source), policy)


ZIP_MAGIC = (b"PK\x03\x04", b"PK\x05\x06")


def looks_like_zip(raw: bytes, filename: str | None = None) -> bool:
    """Zip by magic bytes or a .zip name; anything else is treated as a single general.py."""
    return raw.startswith(ZIP_MAGIC) or (filename or "").lower().endswith(".zip")


def with_runner_entry(files: tuple[BotFile, ...], entry: str | None) -> tuple[BotFile, ...]:
    """The runner loads general.py; give a strategy.py bot that name too."""
    if entry is None or entry == RUNNER_ENTRY or any(f.path == RUNNER_ENTRY for f in files):
        return files
    source = next(f for f in files if f.path == entry)
    return tuple(sorted((*files, BotFile(RUNNER_ENTRY, source.data)), key=lambda f: f.path))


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
