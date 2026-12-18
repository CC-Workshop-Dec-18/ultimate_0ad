"""'Report a bug': the public /report page and `POST /api/report`; the admin's bug-report queue.
Not in the API docs: the form is for people (the page), the rest is admin-only.

No login, no keys. Per client IP: 5 reports in 10 minutes. The report is stored first
(`web.bug_reports.ReportStore`), then filed in Linear right away if it can be; otherwise it stays
queued and `report_retry_loop` retries it every minute. Admin: `GET /api/admin/reports`,
`POST /api/admin/reports/retry` and `GET /api/report/<id>/screenshot`.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from starlette.datastructures import UploadFile

from web.app_context import AppContext, error_json, page
from web.bug_reports import (
    DEFAULT_REPORT_POLICY,
    RETRY_EVERY_S,
    ReportPolicy,
    ReportRefusal,
    ReportSender,
    game_context_from,
    is_honeypot_filled,
    parse_report,
)
from web.keys import lookup
from web.routes_rounds import tournament_status
from web.security import Bucket, BucketLimit, client_ip, next_bucket, request_key, retry_after_header_s

log = logging.getLogger("arena.web.report")
TEXT_FIELDS = ("what_happened", "expected", "page", "name", "team", "website")
# Wait this long for Linear while the reporter watches; past it the report stays queued.
SEND_NOW_TIMEOUT_S = 12.0


def report_limit(policy: ReportPolicy) -> BucketLimit:
    return BucketLimit(tokens_per_s=policy.reports_per_window / policy.window_s, burst_tokens=float(policy.reports_per_window))


async def read_screenshot(upload: Any, max_bytes: int) -> bytes | None:
    """The uploaded file's bytes, at most max_bytes + 1 (enough to tell it is too large)."""
    if not isinstance(upload, UploadFile):
        return None
    data = await upload.read(max_bytes + 1)
    return data or None


def thank_you_json(report_id: int, status: str, identifier: str | None, url: str | None) -> dict[str, Any]:
    return {"ok": True, "report_id": report_id, "status": status, "issue": identifier or None, "url": url or None}


def report_router(context: AppContext, sender: ReportSender, policy: ReportPolicy = DEFAULT_REPORT_POLICY) -> APIRouter:
    router = APIRouter()
    settings, store, director = context.settings, context.store, context.director
    buckets: dict[str, Bucket] = {}
    buckets_lock = threading.Lock()
    limit = report_limit(policy)

    def is_admin(key: str) -> bool:
        key_record = lookup(settings, key)
        return key_record is not None and key_record.role == "admin"

    def spend(address: str) -> float:
        """0 when this address may report now, else seconds to wait."""
        with buckets_lock:
            if len(buckets) > 10_000:
                buckets.clear()
            decision = next_bucket(buckets.get(address), time.monotonic(), limit)
            buckets[address] = decision.bucket
        return 0.0 if decision.is_allowed else decision.retry_after_s

    @router.get("/report", include_in_schema=False)
    async def report_page():
        return page("report.html")

    @router.post("/api/report", include_in_schema=False)
    async def submit_report(request: Request):
        wait_s = spend(client_ip(request.scope))
        if wait_s:
            seconds = retry_after_header_s(wait_s)
            return JSONResponse({"error": f"too many reports from your address: try again in {seconds}s", "retry_after": seconds},
                                status_code=429, headers={"Retry-After": str(seconds)})
        try:
            form = await request.form(max_files=1, max_fields=20)
        except Exception:  # noqa: BLE001 — a malformed body is the sender's problem
            return error_json("send the form as multipart/form-data", 400)
        fields = {name: str(form.get(name) or "") for name in TEXT_FIELDS}
        if is_honeypot_filled(fields):
            return JSONResponse(thank_you_json(0, "received", None, None))
        screenshot_bytes = await read_screenshot(form.get("screenshot"), policy.max_screenshot_bytes)
        parsed = parse_report(fields, request.headers.get("user-agent", ""), screenshot_bytes, policy)
        if isinstance(parsed, ReportRefusal):
            return error_json(parsed.error, parsed.http_status)
        game = game_context_from(store.full, tournament_status(director))
        stored = await asyncio.to_thread(sender.store.add, parsed, game)
        log.info("bug report %s stored (%s, page %r)", stored.id, stored.device, stored.page[:80])
        try:
            await asyncio.wait_for(asyncio.to_thread(sender.run, stored.id), timeout=SEND_NOW_TIMEOUT_S)
        except TimeoutError:
            pass
        except Exception:  # noqa: BLE001 — the report is stored; the retry loop sends it later
            log.exception("bug report %s: send failed; queued", stored.id)
        final = await asyncio.to_thread(sender.store.get, stored.id) or stored
        return JSONResponse(thank_you_json(final.id, final.status, final.linear_identifier, final.linear_url))

    @router.get("/api/report/{report_id}/screenshot", include_in_schema=False)
    async def report_screenshot(report_id: int, key: str = Depends(request_key)):
        if not is_admin(key):
            return error_json("admin key required", 403)
        screenshot = await asyncio.to_thread(sender.store.screenshot, report_id)
        if screenshot is None:
            return error_json("no screenshot", 404)
        return Response(screenshot.data, media_type=screenshot.content_type, headers={"Cache-Control": "no-store"})

    @router.get("/api/admin/reports", include_in_schema=False)
    async def admin_reports(key: str = Depends(request_key)):
        if not is_admin(key):
            return error_json("admin key required", 403)
        reports = await asyncio.to_thread(sender.store.newest)
        queued = sum(report.status == "queued" for report in reports)
        return {"queue": {**sender.status.public_json(), "queued": queued}, "reports": [report.public_json() for report in reports]}

    @router.post("/api/admin/reports/retry", include_in_schema=False)
    async def admin_retry(key: str = Depends(request_key)):
        if not is_admin(key):
            return error_json("admin key required", 403)
        results = await asyncio.to_thread(sender.run)
        sent = sum(result.issue is not None for result in results)
        errors = sorted({result.error for result in results if result.error})
        return {"ok": not errors, "tried": len(results), "sent": sent, "errors": errors}

    return router


async def report_retry_loop(sender: ReportSender, stop: asyncio.Event, every_s: float = RETRY_EVERY_S) -> None:
    """At startup check the Linear workspace, then every minute file whatever is still queued."""
    try:
        await asyncio.to_thread(sender.check_at_startup)
    except Exception:  # noqa: BLE001
        log.exception("bug report startup check failed")
    while not stop.is_set():
        try:
            await asyncio.to_thread(sender.run)
        except Exception:  # noqa: BLE001
            log.exception("bug report retry failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=every_s)
        except TimeoutError:
            pass
