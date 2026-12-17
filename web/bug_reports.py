"""Bug reports: participants report a bug on /report; it reaches Mason's Linear.

Flow: `POST /api/report` checks and caps the form (`parse_report`), stores the report in SQLite
(`bug_reports`, migration 009) and only then tries to file it in Linear. A report Linear did not take
(no key, network down, wrong workspace) stays `queued`; `ReportSender` retries the queue every minute
in the background, and the admin page has a 'retry now' button.

SAFETY (Mason): the Linear key comes from `ARENA_LINEAR_API_KEY` (~/.config/arena/env), never from
the repo. It is never printed: `LinearConfig` hides it from repr, errors are stored and logged as
`describe_failure` text (exception class and HTTP status, then scrubbed of the key). Reports go to ONE
workspace only, 'CC Workshop Dec 18': before anything is written, the sender asks Linear which
workspace the key belongs to and refuses any other name (Mason's business workspace must never be
touched); refused reports stay queued.

Pure parts: `ReportPolicy`, `parse_report`, `device_kind`, `sniff_image`, `escape_markdown`,
`issue_title`, `issue_description`, `workspace_verdict`. Edges: `ReportStore` (SQLite),
`HttpLinearTransport` (urllib), `LinearGateway` (GraphQL calls) and `ReportSender` (the queue).
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

log = logging.getLogger("arena.web.bug_reports")

LINEAR_GRAPHQL_URL = "https://api.linear.app/graphql"
WORKSHOP_WORKSPACE = "CC Workshop Dec 18"
WORKSHOP_TEAM = "CC Workshop Dec 18"
WORKSHOP_PROJECT = "Workshop Dec 18"
BUG_LABEL = "Bug"
RETRY_EVERY_S = 60.0
TITLE_CHARS = 80
NO_KEY_ERROR = "Linear key not set (ARENA_LINEAR_API_KEY): queued"


# ---- policy and parsing (pure) ---------------------------------------------------------------


@dataclass(frozen=True)
class ReportPolicy:
    max_what_happened_chars: int = 4000
    max_expected_chars: int = 2000
    max_page_chars: int = 300
    max_name_chars: int = 64
    max_user_agent_chars: int = 400
    max_screenshot_bytes: int = 3 * 1024 * 1024
    # Per client IP: 5 reports in 10 minutes.
    reports_per_window: int = 5
    window_s: float = 600.0
    team_slugs: tuple[str, ...] = ("rome", "athens", "sparta", "gaul", "carthage", "persia", "maurya", "britain")


DEFAULT_REPORT_POLICY = ReportPolicy()
# Multipart framing around the screenshot and the text fields (web/security.py body cap).
REPORT_FORM_OVERHEAD_BYTES = 64 * 1024
CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
PHONE_HINTS = re.compile(r"iPhone|iPod|Android.+Mobile|Windows Phone|Mobile Safari|Mobi\b", re.IGNORECASE)
TABLET_HINTS = re.compile(r"iPad|Android(?!.*Mobile)|Tablet", re.IGNORECASE)


@dataclass(frozen=True)
class Screenshot:
    content_type: str
    data: bytes = field(repr=False)


@dataclass(frozen=True)
class GameContext:
    """Where the workshop was when the report was filed (the 'Agent notes' section)."""

    match_id: str | None = None
    round: int | None = None
    game_time_s: float | None = None


@dataclass(frozen=True)
class ReportInput:
    what_happened: str
    expected: str = ""
    page: str = ""
    reporter_name: str = ""
    team_slug: str = ""
    user_agent: str = ""
    device: str = ""
    screenshot: Screenshot | None = None


@dataclass(frozen=True)
class ReportRefusal:
    http_status: int
    error: str


def clean_text(value: str | None, max_chars: int) -> str | None:
    """Strip control characters (keep newlines and tabs) and trim; None if over the cap."""
    text = CONTROL_CHARS.sub("", str(value or "")).replace("\r\n", "\n").strip()
    return text if len(text) <= max_chars else None


def device_kind(user_agent: str) -> str:
    """'phone', 'tablet' or 'desktop' from a user agent."""
    if PHONE_HINTS.search(user_agent or ""):
        return "phone"
    if TABLET_HINTS.search(user_agent or ""):
        return "tablet"
    return "desktop"


def sniff_image(data: bytes) -> str | None:
    """'image/png' or 'image/jpeg' from the file's own bytes (the browser's claim is not trusted)."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    return None


def parse_report(fields: Mapping[str, str | None], user_agent: str, screenshot_bytes: bytes | None,
                 policy: ReportPolicy = DEFAULT_REPORT_POLICY) -> ReportInput | ReportRefusal:
    """The form → a capped, cleaned report, or why it is refused. Pure."""
    caps = {
        "what_happened": policy.max_what_happened_chars,
        "expected": policy.max_expected_chars,
        "page": policy.max_page_chars,
        "name": policy.max_name_chars,
    }
    cleaned: dict[str, str] = {}
    for name, max_chars in caps.items():
        text = clean_text(fields.get(name), max_chars)
        if text is None:
            return ReportRefusal(413, f"{name.replace('_', ' ')} is too long (up to {max_chars} characters)")
        cleaned[name] = text
    if not cleaned["what_happened"]:
        return ReportRefusal(400, "please say what happened")
    team_slug = (fields.get("team") or "").strip().lower()
    if team_slug and team_slug not in policy.team_slugs:
        return ReportRefusal(400, "unknown team")
    screenshot = None
    if screenshot_bytes:
        if len(screenshot_bytes) > policy.max_screenshot_bytes:
            return ReportRefusal(413, f"screenshot too large (up to {policy.max_screenshot_bytes // (1024 * 1024)} MB)")
        content_type = sniff_image(screenshot_bytes)
        if content_type is None:
            return ReportRefusal(415, "screenshot must be a PNG or JPEG image")
        screenshot = Screenshot(content_type, screenshot_bytes)
    agent = CONTROL_CHARS.sub("", user_agent or "")[: policy.max_user_agent_chars]
    return ReportInput(
        what_happened=cleaned["what_happened"],
        expected=cleaned["expected"],
        page=cleaned["page"],
        reporter_name=cleaned["name"],
        team_slug=team_slug,
        user_agent=agent,
        device=device_kind(agent),
        screenshot=screenshot,
    )


def is_honeypot_filled(fields: Mapping[str, str | None]) -> bool:
    """The hidden 'website' field: people never see it, form-filling bots fill it."""
    return bool((fields.get("website") or "").strip())


# ---- the Linear issue (pure) -------------------------------------------------------------------

MARKDOWN_SPECIAL = re.compile(r"([\\`*_{}\[\]()#+\-.!|<>~@])")


def escape_markdown(text: str) -> str:
    """Backslash-escape every Markdown character, so a report cannot add links, images, mentions,
    headings or HTML to the issue. Newlines stay."""
    return MARKDOWN_SPECIAL.sub(r"\\\1", text)


def issue_title(what_happened: str, max_chars: int = TITLE_CHARS) -> str:
    one_line = " ".join(what_happened.split())
    return "[Bug] " + one_line[:max_chars]


@dataclass(frozen=True)
class StoredReport:
    id: int
    created_at: str
    what_happened: str
    expected: str
    page: str
    reporter_name: str
    team_slug: str
    user_agent: str
    device: str
    has_screenshot: bool
    screenshot_type: str | None
    match_id: str | None
    round: int | None
    game_time_s: float | None
    status: str
    attempts: int
    last_error: str
    last_attempt_at: str | None
    sent_at: str | None
    linear_issue_id: str | None
    linear_identifier: str | None
    linear_url: str | None

    def public_json(self) -> dict[str, Any]:
        """The admin list row (no screenshot bytes)."""
        return {
            "id": self.id, "created_at": self.created_at, "what_happened": self.what_happened,
            "expected": self.expected, "page": self.page, "reporter_name": self.reporter_name,
            "team": self.team_slug, "device": self.device, "user_agent": self.user_agent,
            "has_screenshot": self.has_screenshot, "match_id": self.match_id, "round": self.round,
            "game_time_s": self.game_time_s, "status": self.status, "attempts": self.attempts,
            "last_error": self.last_error, "last_attempt_at": self.last_attempt_at, "sent_at": self.sent_at,
            "linear_identifier": self.linear_identifier, "linear_url": self.linear_url,
        }


def game_clock(seconds: float | None) -> str:
    if seconds is None:
        return "unknown"
    whole = int(seconds)
    return f"{whole // 60}:{whole % 60:02d} ({seconds:.1f} s)"


def issue_description(report: StoredReport, screenshot_markdown: str = "") -> str:
    """The issue body: the reporter's words (escaped), page, device, reporter, then Agent notes."""
    reporter = escape_markdown(report.reporter_name) if report.reporter_name else "anonymous"
    team = escape_markdown(report.team_slug) if report.team_slug else "no team given"

    def quoted(text: str) -> str:
        return "\n".join("> " + line for line in escape_markdown(text).split("\n"))

    lines = [
        "**What happened**", "", quoted(report.what_happened), "",
        "**What they expected**", "", quoted(report.expected) if report.expected else "_not given_", "",
        f"**Page:** {escape_markdown(report.page) if report.page else 'not given'}",
        f"**Device:** {escape_markdown(report.device or 'unknown')}",
        f"**Reporter:** {reporter} ({team})",
        f"**Filed:** {escape_markdown(report.created_at)}",
    ]
    if screenshot_markdown:
        lines += ["", "**Screenshot**", "", screenshot_markdown]
    lines += [
        "", ">>> Agent notes", "",
        f"- Arena report id: {report.id}",
        f"- Match id: {escape_markdown(report.match_id) if report.match_id else 'none'}",
        f"- Round: {report.round if report.round is not None else 'none'}",
        f"- Game time when filed: {game_clock(report.game_time_s)}",
        f"- User agent: {escape_markdown(report.user_agent) if report.user_agent else 'unknown'}",
        "", ">>>",
    ]
    return "\n".join(lines)


# ---- configuration and safety (pure) -----------------------------------------------------------


@dataclass(frozen=True)
class LinearConfig:
    api_key: str = field(default="", repr=False)
    team_name: str = WORKSHOP_TEAM
    project_name: str = WORKSHOP_PROJECT
    label_name: str = BUG_LABEL
    # Never configurable from the env: the only workspace reports may be written to.
    workspace_name: str = WORKSHOP_WORKSPACE
    url: str = LINEAR_GRAPHQL_URL

    @property
    def is_enabled(self) -> bool:
        return bool(self.api_key)


def linear_config_from_env(environ: Mapping[str, str]) -> LinearConfig:
    return LinearConfig(
        api_key=(environ.get("ARENA_LINEAR_API_KEY") or "").strip(),
        team_name=(environ.get("ARENA_LINEAR_TEAM") or "").strip() or WORKSHOP_TEAM,
    )


def workspace_verdict(actual_name: str | None, expected_name: str = WORKSHOP_WORKSPACE) -> str:
    """'' when the key's workspace is the workshop one, else why sending is refused."""
    if actual_name == expected_name:
        return ""
    return f"refused: the Linear key belongs to workspace {actual_name!r}, not {expected_name!r}; queued"


def scrub(text: str, secret: str) -> str:
    return text.replace(secret, "[redacted]") if secret else text


def describe_failure(error: BaseException, secret: str) -> str:
    """A failure as safe text: the exception class and HTTP status, never headers or the key."""
    if isinstance(error, urllib.error.HTTPError):
        text = f"Linear HTTP {error.code}"
    elif isinstance(error, LinearError):
        text = str(error)
    else:
        text = f"Linear unreachable ({type(error).__name__})"
    return scrub(text, secret)[:300]


# ---- Linear edge -------------------------------------------------------------------------------


class LinearError(Exception):
    """A GraphQL error or an unexpected answer. The message never holds the key."""


class LinearTransport(Protocol):
    def graphql(self, query: str, variables: Mapping[str, Any]) -> dict[str, Any]: ...

    def upload(self, url: str, headers: Mapping[str, str], data: bytes) -> None: ...


@dataclass(frozen=True)
class HttpLinearTransport:
    """The real API over urllib. The key goes in one header and nowhere else."""

    config: LinearConfig
    timeout_s: float = 10.0

    def graphql(self, query: str, variables: Mapping[str, Any]) -> dict[str, Any]:
        body = json.dumps({"query": query, "variables": dict(variables)}).encode()
        request = urllib.request.Request(self.config.url, data=body, method="POST", headers={
            "Content-Type": "application/json", "Authorization": self.config.api_key, "User-Agent": "arena-bug-reports",
        })
        with urllib.request.urlopen(request, timeout=self.timeout_s) as response:  # noqa: S310 (fixed https URL)
            answer = json.loads(response.read().decode())
        if answer.get("errors"):
            messages = "; ".join(str(error.get("message", "error")) for error in answer["errors"])
            raise LinearError(scrub("Linear: " + messages, self.config.api_key)[:300])
        return answer.get("data") or {}

    def upload(self, url: str, headers: Mapping[str, str], data: bytes) -> None:
        request = urllib.request.Request(url, data=data, method="PUT", headers=dict(headers))
        with urllib.request.urlopen(request, timeout=self.timeout_s):  # noqa: S310 (Linear's signed upload URL)
            pass


VIEWER_QUERY = "query { viewer { organization { name } } }"
TEAMS_QUERY = "query($name: String!) { teams(filter: {name: {eq: $name}}) { nodes { id name } } }"
LABELS_QUERY = ("query($name: String!) { issueLabels(filter: {name: {eqIgnoreCase: $name}}) "
                "{ nodes { id name team { id } } } }")
LABEL_CREATE = ("mutation($name: String!, $teamId: String!) { issueLabelCreate(input: {name: $name, teamId: $teamId}) "
                "{ success issueLabel { id } } }")
PROJECTS_QUERY = "query($name: String!) { projects(filter: {name: {eq: $name}}) { nodes { id name } } }"
FILE_UPLOAD = ("mutation($contentType: String!, $filename: String!, $size: Int!) { fileUpload(contentType: $contentType, "
               "filename: $filename, size: $size) { success uploadFile { uploadUrl assetUrl headers { key value } } } }")
ISSUE_CREATE = ("mutation($input: IssueCreateInput!) { issueCreate(input: $input) "
                "{ success issue { id identifier url } } }")


@dataclass(frozen=True)
class FiledIssue:
    issue_id: str
    identifier: str
    url: str


@dataclass(frozen=True)
class LinearTarget:
    """Where issues go, looked up once by name: the team, the Bug label and the project (if any)."""

    team_id: str
    label_id: str | None
    project_id: str | None


class LinearGateway:
    """The few GraphQL calls a report needs. Every write first checks the workspace name."""

    def __init__(self, transport: LinearTransport, config: LinearConfig) -> None:
        self.transport = transport
        self.config = config
        self.target: LinearTarget | None = None
        self.verified_workspace = False

    def check_workspace(self) -> str:
        """'' when the key is the workshop workspace's; otherwise the refusal (and nothing is written)."""
        data = self.transport.graphql(VIEWER_QUERY, {})
        name = (((data.get("viewer") or {}).get("organization")) or {}).get("name")
        verdict = workspace_verdict(name, self.config.workspace_name)
        self.verified_workspace = not verdict
        return verdict

    def resolve_target(self) -> LinearTarget:
        if self.target is not None:
            return self.target
        teams = (self.transport.graphql(TEAMS_QUERY, {"name": self.config.team_name}).get("teams") or {}).get("nodes") or []
        if not teams:
            raise LinearError(f"Linear team {self.config.team_name!r} not found")
        team_id = teams[0]["id"]
        labels = (self.transport.graphql(LABELS_QUERY, {"name": self.config.label_name}).get("issueLabels") or {}).get("nodes") or []
        usable = [label for label in labels if not label.get("team") or label["team"].get("id") == team_id]
        label_id = usable[0]["id"] if usable else None
        if label_id is None:
            created = self.transport.graphql(LABEL_CREATE, {"name": self.config.label_name, "teamId": team_id}).get("issueLabelCreate") or {}
            label_id = (created.get("issueLabel") or {}).get("id")
        projects = (self.transport.graphql(PROJECTS_QUERY, {"name": self.config.project_name}).get("projects") or {}).get("nodes") or []
        self.target = LinearTarget(team_id, label_id, projects[0]["id"] if projects else None)
        return self.target

    def upload_screenshot(self, report_id: int, content_type: str, data: bytes) -> str | None:
        """Linear's fileUpload flow: ask for a signed URL, PUT the bytes, return the asset URL."""
        extension = "png" if content_type == "image/png" else "jpg"
        answer = self.transport.graphql(FILE_UPLOAD, {"contentType": content_type, "filename": f"report-{report_id}.{extension}", "size": len(data)})
        upload = (answer.get("fileUpload") or {}).get("uploadFile") or {}
        if not upload.get("uploadUrl") or not upload.get("assetUrl"):
            return None
        headers = {"Content-Type": content_type, "Cache-Control": "public, max-age=31536000"}
        headers.update({header["key"]: header["value"] for header in upload.get("headers") or []})
        self.transport.upload(upload["uploadUrl"], headers, data)
        return upload["assetUrl"]

    def create_issue(self, title: str, description: str) -> FiledIssue:
        if not self.verified_workspace:
            raise LinearError("workspace not verified")
        target = self.resolve_target()
        issue_input: dict[str, Any] = {"teamId": target.team_id, "title": title, "description": description}
        if target.label_id:
            issue_input["labelIds"] = [target.label_id]
        if target.project_id:
            issue_input["projectId"] = target.project_id
        created = self.transport.graphql(ISSUE_CREATE, {"input": issue_input}).get("issueCreate") or {}
        issue = created.get("issue") or {}
        if not created.get("success") or not issue.get("id"):
            raise LinearError("Linear did not create the issue")
        return FiledIssue(issue["id"], issue.get("identifier") or "", issue.get("url") or "")


# ---- SQLite edge -------------------------------------------------------------------------------


def utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


REPORT_COLUMNS = ("id, created_at, what_happened, expected, page, reporter_name, team_slug, user_agent, device, "
                  "screenshot IS NOT NULL AS has_screenshot, screenshot_type, match_id, round, game_time_s, status, "
                  "attempts, last_error, last_attempt_at, sent_at, linear_issue_id, linear_identifier, linear_url")


def stored_from_row(row: sqlite3.Row) -> StoredReport:
    values = dict(row)
    values["has_screenshot"] = bool(values["has_screenshot"])
    return StoredReport(**values)


class ReportStore:
    """`bug_reports` in the full database. Short connections; one lock for writers."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.lock = threading.Lock()
        self.is_migrated = False

    def connection(self) -> sqlite3.Connection:
        from arena.db import connect, migrate

        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        connection = connect(self.db_path)
        if not self.is_migrated:
            migrate(connection)
            self.is_migrated = True
        connection.row_factory = sqlite3.Row
        return connection

    def add(self, report: ReportInput, context: GameContext, created_at: str | None = None) -> StoredReport:
        screenshot = report.screenshot
        with self.lock:
            connection = self.connection()
            try:
                cursor = connection.execute(
                    "INSERT INTO bug_reports (created_at, what_happened, expected, page, reporter_name, team_slug, user_agent, "
                    "device, screenshot, screenshot_type, match_id, round, game_time_s) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (created_at or utc_now(), report.what_happened, report.expected, report.page, report.reporter_name,
                     report.team_slug, report.user_agent, report.device, screenshot.data if screenshot else None,
                     screenshot.content_type if screenshot else None, context.match_id, context.round, context.game_time_s),
                )
                connection.commit()
                report_id = int(cursor.lastrowid or 0)
            finally:
                connection.close()
        stored = self.get(report_id)
        assert stored is not None
        return stored

    def get(self, report_id: int) -> StoredReport | None:
        connection = self.connection()
        try:
            row = connection.execute(f"SELECT {REPORT_COLUMNS} FROM bug_reports WHERE id = ?", (report_id,)).fetchone()
        finally:
            connection.close()
        return stored_from_row(row) if row else None

    def screenshot(self, report_id: int) -> Screenshot | None:
        connection = self.connection()
        try:
            row = connection.execute("SELECT screenshot, screenshot_type FROM bug_reports WHERE id = ?", (report_id,)).fetchone()
        finally:
            connection.close()
        if row is None or row["screenshot"] is None:
            return None
        return Screenshot(row["screenshot_type"] or "image/png", bytes(row["screenshot"]))

    def newest(self, limit: int = 200) -> list[StoredReport]:
        connection = self.connection()
        try:
            rows = connection.execute(f"SELECT {REPORT_COLUMNS} FROM bug_reports ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        finally:
            connection.close()
        return [stored_from_row(row) for row in rows]

    def queued(self) -> list[StoredReport]:
        connection = self.connection()
        try:
            rows = connection.execute(f"SELECT {REPORT_COLUMNS} FROM bug_reports WHERE status = 'queued' ORDER BY id").fetchall()
        finally:
            connection.close()
        return [stored_from_row(row) for row in rows]

    def mark_attempt(self, report_id: int, error: str) -> None:
        self._write("UPDATE bug_reports SET attempts = attempts + 1, last_error = ?, last_attempt_at = ? WHERE id = ?",
                    (error, utc_now(), report_id))

    def mark_sent(self, report_id: int, issue: FiledIssue) -> None:
        now = utc_now()
        self._write("UPDATE bug_reports SET status = 'sent', attempts = attempts + 1, last_error = '', last_attempt_at = ?, "
                    "sent_at = ?, linear_issue_id = ?, linear_identifier = ?, linear_url = ? WHERE id = ?",
                    (now, now, issue.issue_id, issue.identifier, issue.url, report_id))

    def _write(self, sql: str, parameters: tuple[Any, ...]) -> None:
        with self.lock:
            connection = self.connection()
            try:
                connection.execute(sql, parameters)
                connection.commit()
            finally:
                connection.close()


# ---- the queue ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class SendResult:
    report_id: int
    issue: FiledIssue | None = None
    error: str = ""


@dataclass(frozen=True)
class QueueStatus:
    is_enabled: bool
    workspace_error: str = ""
    last_run_at: str | None = None

    def public_json(self) -> dict[str, Any]:
        return {"linear_enabled": self.is_enabled, "workspace_error": self.workspace_error, "last_run_at": self.last_run_at}


def screenshot_link(base_url: str, report_id: int) -> str:
    return f"Screenshot (admin only): {base_url.rstrip('/')}/api/report/{report_id}/screenshot" if base_url else ""


class ReportSender:
    """Files queued reports in Linear, oldest first. One run at a time; safe to call from any thread."""

    def __init__(self, store: ReportStore, config: LinearConfig,
                 transport_factory: Callable[[LinearConfig], LinearTransport] = HttpLinearTransport,
                 public_base_url: str = "") -> None:
        self.store = store
        self.config = config
        self.gateway = LinearGateway(transport_factory(config), config) if config.is_enabled else None
        self.public_base_url = public_base_url
        self.status = QueueStatus(is_enabled=config.is_enabled)
        self.run_lock = threading.Lock()

    def guard(self) -> str:
        """Check the workspace once per run until it passes; '' means writing is allowed."""
        assert self.gateway is not None
        if self.gateway.verified_workspace:
            return ""
        try:
            verdict = self.gateway.check_workspace()
        except Exception as error:  # noqa: BLE001 — any failure keeps the queue
            return describe_failure(error, self.config.api_key)
        if verdict:
            log.warning("bug reports: %s", verdict)
        return verdict

    def check_at_startup(self) -> str:
        """At startup: is the key the workshop workspace's? Logs the verdict (never the key)."""
        if self.gateway is None:
            log.info("bug reports: no Linear key set; reports are stored and queued")
            return NO_KEY_ERROR
        with self.run_lock:
            verdict = self.guard()
            self.status = replace(self.status, workspace_error=verdict)
        if not verdict:
            log.info("bug reports: Linear workspace %r verified", self.config.workspace_name)
        return verdict

    def send_one(self, report: StoredReport) -> SendResult:
        assert self.gateway is not None
        try:
            screenshot_markdown = ""
            if report.has_screenshot:
                screenshot = self.store.screenshot(report.id)
                asset_url = None
                if screenshot is not None:
                    try:
                        asset_url = self.gateway.upload_screenshot(report.id, screenshot.content_type, screenshot.data)
                    except Exception as error:  # noqa: BLE001 — fall back to the admin-only link
                        log.warning("bug report %s: screenshot upload failed: %s", report.id, describe_failure(error, self.config.api_key))
                screenshot_markdown = f"![screenshot]({asset_url})" if asset_url else screenshot_link(self.public_base_url, report.id)
            issue = self.gateway.create_issue(issue_title(report.what_happened), issue_description(report, screenshot_markdown))
        except Exception as error:  # noqa: BLE001
            message = describe_failure(error, self.config.api_key)
            self.store.mark_attempt(report.id, message)
            return SendResult(report.id, error=message)
        self.store.mark_sent(report.id, issue)
        return SendResult(report.id, issue=issue)

    def run(self, only_report_id: int | None = None) -> list[SendResult]:
        """Send the queue (or one report). A wrong workspace or no key sends nothing and keeps all queued."""
        with self.run_lock:
            pending = self.store.queued()
            if only_report_id is not None:
                pending = [report for report in pending if report.id == only_report_id]
            if self.gateway is None:
                self.status = replace(self.status, last_run_at=utc_now())
                for report in pending:
                    if report.last_error != NO_KEY_ERROR:
                        self.store.mark_attempt(report.id, NO_KEY_ERROR)
                return [SendResult(report.id, error=NO_KEY_ERROR) for report in pending]
            refusal = self.guard() if pending else ""
            self.status = replace(self.status, workspace_error=refusal, last_run_at=utc_now())
            if refusal:
                for report in pending:
                    self.store.mark_attempt(report.id, refusal)
                return [SendResult(report.id, error=refusal) for report in pending]
            results = [self.send_one(report) for report in pending]
        failures = [result for result in results if result.error]
        if failures:
            log.warning("bug reports: %d of %d not sent yet (%s)", len(failures), len(results), failures[-1].error)
        return results


def game_context_from(full: Mapping[str, Any] | None, tournament: Mapping[str, Any] | None) -> GameContext:
    """The live match id and game time (from the store's snapshot) and the tournament round."""
    full = full or {}
    try:
        game_time_s = float(full["t"]) if full.get("t") is not None else None
    except (TypeError, ValueError):
        game_time_s = None
    round_number = (tournament or {}).get("round")
    return GameContext(
        match_id=str(full["match"]) if full.get("match") else None,
        round=int(round_number) if isinstance(round_number, int | float) and round_number else None,
        game_time_s=game_time_s,
    )
