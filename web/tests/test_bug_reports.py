"""'Report a bug' (/report, POST /api/report, web/bug_reports.py): the form, the per-IP limit, escaping,
store-then-send with a fake Linear, and the guard that refuses any workspace but 'CC Workshop Dec 18'.
The real Linear API is never called: every sender here gets a FakeLinear transport."""

from __future__ import annotations

import io
import json
import logging
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from web.app import create_app
from web.bug_reports import (
    GameContext,
    LinearConfig,
    ReportSender,
    ReportStore,
    StoredReport,
    describe_failure,
    device_kind,
    escape_markdown,
    issue_description,
    issue_title,
    linear_config_from_env,
    parse_report,
    workspace_verdict,
)
from web.keys import by_role

SECRET = "lin_api_TESTSECRET0123456789"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 Safari/604.1"


class FakeLinear:
    """Answers the GraphQL calls web/bug_reports.py makes; records every call."""

    def __init__(self, workspace="CC Workshop Dec 18", fail_creates=0, has_label=False, has_project=True):
        self.workspace = workspace
        self.fail_creates = fail_creates
        self.has_label = has_label
        self.has_project = has_project
        self.calls: list[tuple[str, dict]] = []
        self.uploads: list[tuple[str, dict, bytes]] = []
        self.issues: list[dict] = []

    def graphql(self, query, variables):
        self.calls.append((query, dict(variables)))
        if "viewer" in query:
            return {"viewer": {"organization": {"name": self.workspace}}}
        if "teams(" in query:
            return {"teams": {"nodes": [{"id": "team-1", "name": variables["name"]}]}}
        if "issueLabels(" in query:
            return {"issueLabels": {"nodes": [{"id": "label-bug", "name": "Bug", "team": None}] if self.has_label else []}}
        if "issueLabelCreate" in query:
            self.has_label = True
            return {"issueLabelCreate": {"success": True, "issueLabel": {"id": "label-new"}}}
        if "projects(" in query:
            return {"projects": {"nodes": [{"id": "project-1", "name": variables["name"]}] if self.has_project else []}}
        if "fileUpload" in query:
            return {"fileUpload": {"success": True, "uploadFile": {"uploadUrl": "https://uploads.example/put", "assetUrl": "https://uploads.example/a.png",
                                                                   "headers": [{"key": "x-amz-acl", "value": "private"}]}}}
        if "issueCreate" in query:
            if self.fail_creates:
                self.fail_creates -= 1
                raise ConnectionError("network down " + SECRET)
            number = 41 + len(self.issues) + 1
            self.issues.append(variables["input"])
            return {"issueCreate": {"success": True, "issue": {"id": f"uuid-{number}", "identifier": f"CC-{number}", "url": f"https://linear.app/cc/issue/CC-{number}"}}}
        raise AssertionError("unexpected query " + query)

    def upload(self, url, headers, data):
        self.uploads.append((url, dict(headers), data))

    @property
    def writes(self):
        return [query for query, _ in self.calls if query.lstrip().startswith("mutation")]


def sender_for(tmp_path, fake, key=SECRET):
    return ReportSender(ReportStore(tmp_path / "arena.db"), LinearConfig(api_key=key), transport_factory=lambda _config: fake,
                        public_base_url="https://arena.example")


@pytest.fixture
def make_client(settings, tmp_path):
    clients = []

    def build(fake=None, key=SECRET):
        settings.history_db = str(tmp_path / "arena.db")
        settings.public_db = str(tmp_path / "arena_public.db")
        sender = sender_for(tmp_path, fake or FakeLinear(), key)
        client = TestClient(create_app(settings, ingest=False, report_sender=sender))
        client.__enter__()
        clients.append(client)
        return client, sender

    yield build
    for client in clients:
        client.__exit__(None, None, None)


def report(client, ip="203.0.113.7", **fields):
    data = {"what_happened": "Upload said queued for round 3 but round 3 played my old bot", "page": "/team/rome", **fields}
    files = {}
    if "screenshot" in data:
        files["screenshot"] = ("shot.png", io.BytesIO(data.pop("screenshot")), "image/png")
    return client.post("/api/report", data=data, files=files or None,
                       headers={"CF-Connecting-IP": ip, "User-Agent": IPHONE})


# ---- the page and the form ---------------------------------------------------------------------


def test_report_page_is_public_and_linked_from_home_nav_and_footer(make_client):
    client, _ = make_client()
    page = client.get("/report")
    assert page.status_code == 200 and 'name="what_happened"' in page.text and 'name="website"' in page.text
    assert 'type="file"' in page.text and 'accept="image/png,image/jpeg"' in page.text
    assert "/report" in client.get("/about").text
    assert '"/report"' in client.get("/static/js/nav.js").text
    for path in ("/", "/join", "/live", "/standings"):
        assert "/static/js/footer.js" in client.get(path).text, path


def test_a_report_is_filed_in_linear_and_the_answer_carries_the_issue_id(make_client):
    fake = FakeLinear()
    client, sender = make_client(fake)
    answer = report(client, name="Ana", team="rome", expected="my new bot", screenshot=PNG)
    body = answer.json()
    assert answer.status_code == 200 and body["issue"] == "CC-42" and body["url"].endswith("CC-42") and body["status"] == "sent"
    issue = fake.issues[0]
    assert issue["title"] == "[Bug] Upload said queued for round 3 but round 3 played my old bot"
    assert issue["teamId"] == "team-1" and issue["labelIds"] == ["label-new"] and issue["projectId"] == "project-1"
    assert "Ana" in issue["description"] and "phone" in issue["description"] and ">>> Agent notes" in issue["description"]
    assert "![screenshot](https://uploads.example/a.png)" in issue["description"] and fake.uploads[0][2] == PNG
    stored = sender.store.get(body["report_id"])
    assert stored.linear_identifier == "CC-42" and stored.linear_issue_id == "uuid-42" and stored.device == "phone"


def test_the_form_refuses_empty_too_long_and_non_images(make_client):
    client, _ = make_client()
    assert report(client, what_happened="   ").status_code == 400
    assert report(client, ip="203.0.113.8", what_happened="x" * 4001).status_code == 413
    assert report(client, ip="203.0.113.9", screenshot=b"GIF89a....").status_code == 415
    assert report(client, ip="203.0.113.10", screenshot=b"\x89PNG\r\n\x1a\n" + b"0" * (3 * 1024 * 1024)).status_code == 413
    assert report(client, ip="203.0.113.11", team="atlantis").status_code == 400


def test_the_honeypot_is_answered_but_never_stored_or_sent(make_client):
    fake = FakeLinear()
    client, sender = make_client(fake)
    body = report(client, website="http://spam.example").json()
    assert body["ok"] and body["issue"] is None and sender.store.newest() == [] and fake.issues == []


def test_five_reports_per_ip_in_ten_minutes(make_client):
    client, _ = make_client()
    assert [report(client).status_code for _ in range(5)] == [200] * 5
    refused = report(client)
    assert refused.status_code == 429 and int(refused.headers["Retry-After"]) > 60
    assert report(client, ip="198.51.100.2").status_code == 200  # another address is not slowed


# ---- escaping ----------------------------------------------------------------------------------


def test_reporter_text_cannot_add_markdown_links_mentions_or_html_to_the_issue():
    hostile = "[click](https://evil.example) ![x](https://evil.example/t.png) @mason <script>alert(1)</script> # Heading"
    parsed = parse_report({"what_happened": hostile, "name": "**Bo**", "page": "/x)"}, IPHONE, None)
    row = StoredReport(1, "2026-12-18T10:00:00Z", parsed.what_happened, "", parsed.page, parsed.reporter_name, "", parsed.user_agent,
                       parsed.device, False, None, "A", 3, 125.0, "queued", 0, "", None, None, None, None, None)
    description = issue_description(row)
    assert "[click](" not in description and "![x](" not in description and "<script>" not in description
    assert "\\[click\\]\\(https://evil\\.example\\)" in description and "\\@mason" in description and "\\*\\*Bo\\*\\*" in description
    assert "- Match id: A" in description and "- Round: 3" in description and "2:05" in description
    assert escape_markdown("a_b") == "a\\_b"
    assert issue_title("x" * 200) == "[Bug] " + "x" * 80


def test_the_admin_page_and_report_page_render_values_as_text_not_html(make_client):
    client, _ = make_client()
    admin_script = client.get("/static/js/adminreports.js").text
    assert "esc(text)" in admin_script and "esc(report.page" in admin_script and "esc(report.reporter_name" in admin_script
    script = client.get("/static/js/report.js").text
    assert "innerHTML" not in script and "textContent" in script


def test_control_characters_are_stripped_and_the_device_is_told_apart():
    parsed = parse_report({"what_happened": "boom\x00\x1b[31m red"}, "Mozilla/5.0 (X11; Linux x86_64)", None)
    assert parsed.what_happened == "boom[31m red" and parsed.device == "desktop"
    assert device_kind(IPHONE) == "phone" and device_kind("Mozilla/5.0 (iPad; CPU OS 17_0 like Mac OS X)") == "tablet"


# ---- store first, then send; queue and retry ------------------------------------------------------


def test_a_report_is_stored_and_queued_when_linear_fails_then_sent_on_retry(make_client, settings, caplog):
    fake = FakeLinear(fail_creates=1)
    client, sender = make_client(fake)
    caplog.set_level(logging.DEBUG)
    body = report(client).json()
    assert body["status"] == "queued" and body["issue"] is None and body["report_id"] == 1
    queued = sender.store.get(1)
    assert queued.status == "queued" and queued.attempts == 1 and queued.last_error == "Linear unreachable (ConnectionError)"
    admin = {"Authorization": "Bearer " + by_role(settings, "admin").key}
    listing = client.get("/api/admin/reports", headers=admin).json()
    assert listing["queue"]["queued"] == 1 and listing["reports"][0]["status"] == "queued"
    retry = client.post("/api/admin/reports/retry", headers=admin).json()
    assert retry == {"ok": True, "tried": 1, "sent": 1, "errors": []}
    sent = sender.store.get(1)
    assert sent.status == "sent" and sent.linear_identifier == "CC-42" and sent.linear_url.endswith("CC-42")
    assert client.get("/api/admin/reports", headers=admin).json()["reports"][0]["linear_identifier"] == "CC-42"
    assert SECRET not in caplog.text and SECRET not in str(listing)


def test_without_a_key_reports_are_stored_and_queued(make_client, settings):
    fake = FakeLinear()
    client, sender = make_client(fake, key="")
    body = report(client).json()
    assert body["status"] == "queued" and fake.calls == []
    assert sender.store.get(body["report_id"]).last_error.startswith("Linear key not set")


def test_admin_list_retry_and_screenshot_need_the_admin_key(make_client, settings):
    client, _ = make_client(FakeLinear(fail_creates=5))
    body = report(client, screenshot=PNG).json()
    team = {"X-Team-Key": by_role(settings, "team").key}
    for method, path in (("GET", "/api/admin/reports"), ("POST", "/api/admin/reports/retry"), ("GET", f"/api/report/{body['report_id']}/screenshot")):
        assert client.request(method, path).status_code == 403, path
        assert client.request(method, path, headers=team).status_code == 403, path
    admin = {"Authorization": "Bearer " + by_role(settings, "admin").key}
    shot = client.get(f"/api/report/{body['report_id']}/screenshot", headers=admin)
    assert shot.status_code == 200 and shot.content == PNG and shot.headers["content-type"] == "image/png"


def test_when_the_screenshot_upload_fails_the_issue_links_the_admin_only_copy(tmp_path):
    class NoUpload(FakeLinear):
        def upload(self, url, headers, data):
            raise ConnectionError("s3 down")

    fake = NoUpload()
    sender = sender_for(tmp_path, fake)
    parsed = parse_report({"what_happened": "broken"}, IPHONE, PNG)
    stored = sender.store.add(parsed, GameContext("A", 2, 61.0))
    [result] = sender.run()
    assert result.issue is not None
    assert f"https://arena.example/api/report/{stored.id}/screenshot" in fake.issues[0]["description"]


# ---- the workspace guard ----------------------------------------------------------------------


def test_a_key_for_another_workspace_is_refused_and_nothing_is_written(tmp_path, caplog):
    fake = FakeLinear(workspace="CSRebar")
    sender = sender_for(tmp_path, fake)
    caplog.set_level(logging.WARNING)
    assert "CSRebar" in sender.check_at_startup()
    sender.store.add(parse_report({"what_happened": "boom"}, IPHONE, None), GameContext())
    [result] = sender.run()
    assert result.issue is None and "refused" in result.error
    assert fake.writes == [] and fake.issues == [] and fake.uploads == []
    assert [query for query, _ in fake.calls if "viewer" not in query] == []  # not even a team lookup
    assert sender.store.get(1).status == "queued" and "refused" in caplog.text and SECRET not in caplog.text


def test_the_workspace_name_must_match_exactly():
    assert workspace_verdict("CC Workshop Dec 18") == ""
    for other in ("CSRebar", "cc workshop dec 18", "CC Workshop Dec 18 ", None, ""):
        assert workspace_verdict(other).startswith("refused"), other


def test_the_workspace_cannot_be_changed_from_the_env_and_the_key_is_never_printed():
    config = linear_config_from_env({"ARENA_LINEAR_API_KEY": SECRET, "ARENA_LINEAR_TEAM": "Other team", "ARENA_LINEAR_WORKSPACE": "CSRebar"})
    assert config.workspace_name == "CC Workshop Dec 18" and config.team_name == "Other team"
    assert SECRET not in repr(config) and SECRET not in repr(ReportSender(ReportStore(":memory:"), config, transport_factory=lambda _c: FakeLinear()).__dict__)
    assert SECRET not in describe_failure(RuntimeError(SECRET), SECRET)
    assert linear_config_from_env({"ARENA_LINEAR_TEAM": ""}).team_name == "CC Workshop Dec 18"


def test_the_bug_reports_table_is_not_in_the_public_database():
    from arena.public_db import PUBLIC_TABLES

    assert "bug_reports" not in PUBLIC_TABLES


# ---- the footer link never carries a key -------------------------------------------------------

FOOTER_JS = Path(__file__).resolve().parents[1] / "static" / "js" / "footer.js"
NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="needs node to load footer.js")
def test_the_footer_link_names_the_page_but_never_an_admin_key_or_query():
    script = (f"const footer = require({json.dumps(str(FOOTER_JS))}); console.log(JSON.stringify(["
              "footer.reportHref('/team/rome'), footer.safePage('/admin/SECRETKEY/rounds'), footer.safePage('/admin/SECRETKEY'),"
              "footer.safePage('/t/ccworkshop_rome_1234'), footer.safePage('/live?key=abc')]));")
    output = subprocess.run([NODE, "-e", script], capture_output=True, text=True, check=True, timeout=30).stdout
    assert json.loads(output) == ["/report?from=%2Fteam%2Frome", "/admin/…/rounds", "/admin/…", "/t/…", "/live"]


def test_the_http_transport_sends_the_key_only_in_the_authorization_header_and_scrubs_errors():
    """Against a local fake server (never api.linear.app)."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from web.bug_reports import HttpLinearTransport, LinearError

    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            seen.append((self.path, self.headers.get("Authorization"), body))
            answer = {"errors": [{"message": "bad key " + SECRET}]} if b"broken" in body else {"data": {"viewer": {"organization": {"name": "CC Workshop Dec 18"}}}}
            payload = json.dumps(answer).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        transport = HttpLinearTransport(LinearConfig(api_key=SECRET, url=f"http://127.0.0.1:{server.server_port}/graphql"))
        assert transport.graphql("query { viewer { organization { name } } }", {})["viewer"]["organization"]["name"] == "CC Workshop Dec 18"
        assert seen[0][1] == SECRET and SECRET.encode() not in seen[0][2]
        with pytest.raises(LinearError) as raised:
            transport.graphql("query broken", {})
        assert SECRET not in str(raised.value) and "[redacted]" in str(raised.value)
    finally:
        server.shutdown()
