"""Rule-based failure classification for diagnostics runs.

The analyzer inspects widget validation, CORS findings, network failures,
console errors, and JavaScript exceptions to produce a single primary
diagnosis. Rules are ordered from most specific to least specific.
"""

from __future__ import annotations

import logging
import re
from urllib.parse import urlparse

from src.models import (
    CorsFindings,
    DiagnosisCategory,
    NetworkRequestRecord,
    PageErrorRecord,
    RunStatus,
    WidgetValidation,
)

logger = logging.getLogger(__name__)

_CDN_HOST_HINTS: tuple[str, ...] = (
    "cloudfront.net",
    "cloudfront",
    "akamai",
    "fastly",
    "cdn.",
    "jsdelivr",
    "unpkg.com",
    "cloudflare",
)

_CDN_ERROR_HINTS: tuple[re.Pattern[str], ...] = (
    re.compile(r"cloudfront", re.IGNORECASE),
    re.compile(r"403\s*error", re.IGNORECASE),
    re.compile(r"the\s+request\s+could\s+not\s+be\s+satisfied", re.IGNORECASE),
    re.compile(r"access\s+denied", re.IGNORECASE),
    re.compile(r"error\s+from\s+cloudfront", re.IGNORECASE),
)


class Analyzer:
    """Classify a diagnostics run into a primary :class:`DiagnosisCategory`."""

    def analyze(
        self,
        *,
        widget: WidgetValidation,
        cors: CorsFindings,
        network_requests: list[NetworkRequestRecord],
        page_errors: list[PageErrorRecord],
        console_error_count: int,
        widget_script: str,
    ) -> tuple[RunStatus, DiagnosisCategory, str]:
        """Produce status, diagnosis category, and a short human detail string.

        Args:
            widget: Widget validation results.
            cors: CORS detection findings.
            network_requests: All captured network records.
            page_errors: Uncaught JS exceptions.
            console_error_count: Number of console messages at error level.
            widget_script: Configured widget script URL (for CDN matching).

        Returns:
            ``(status, diagnosis, detail)`` tuple.
        """
        failed = [r for r in network_requests if r.failed or _is_http_error(r)]
        widget_related_failures = [
            r for r in failed if _relates_to_widget(r.url, widget_script)
        ]

        # Success path.
        if widget.passed and not cors.likely_cors:
            detail = "Widget loaded, executed, and is visible in the DOM."
            logger.info("Diagnosis: PASS — %s", detail)
            return RunStatus.PASSED, DiagnosisCategory.PASS, detail

        # CORS takes priority when signals are present and the widget failed.
        if cors.likely_cors and not widget.passed:
            detail = _cors_detail(cors)
            logger.info("Diagnosis: CORS — %s", detail)
            return RunStatus.FAILED, DiagnosisCategory.CORS, detail

        # CDN / CloudFront issues on the widget script or related assets.
        if _looks_like_cdn_failure(widget_related_failures, widget_script, page_errors):
            detail = _cdn_detail(widget_related_failures, widget_script)
            logger.info("Diagnosis: CloudFront / CDN — %s", detail)
            return RunStatus.FAILED, DiagnosisCategory.CLOUDFRONT_CDN, detail

        # Widget script never requested or returned non-200 → integration.
        if not widget.page_loaded:
            detail = "Customer page failed to load."
            logger.info("Diagnosis: Customer Integration Problem — %s", detail)
            return (
                RunStatus.FAILED,
                DiagnosisCategory.CUSTOMER_INTEGRATION_PROBLEM,
                detail,
            )

        if not widget.widget_script_requested:
            detail = (
                "Widget script was never requested; the embed snippet may be "
                "missing or blocked on the customer page."
            )
            logger.info("Diagnosis: Customer Integration Problem — %s", detail)
            return (
                RunStatus.FAILED,
                DiagnosisCategory.CUSTOMER_INTEGRATION_PROBLEM,
                detail,
            )

        if widget.widget_script_requested and not widget.widget_script_status_200:
            # Non-CDN HTTP failure on the script itself.
            detail = "Widget script was requested but did not return HTTP 200."
            if widget_related_failures:
                detail += f" Failures: {_summarize_urls(widget_related_failures)}"
            logger.info("Diagnosis: CloudFront / CDN — %s", detail)
            return RunStatus.FAILED, DiagnosisCategory.CLOUDFRONT_CDN, detail

        # Backend API failures (XHR/fetch 4xx/5xx or failed), widget present-ish.
        api_failures = [
            r
            for r in failed
            if r.resource_type in {"fetch", "xhr"}
            and not _relates_to_widget(r.url, widget_script)
        ]
        if api_failures and (widget.widget_in_dom or widget.widget_script_status_200):
            detail = f"Backend/API requests failed: {_summarize_urls(api_failures)}"
            logger.info("Diagnosis: Backend API Failure — %s", detail)
            return RunStatus.FAILED, DiagnosisCategory.BACKEND_API_FAILURE, detail

        # JS runtime errors that likely prevented the widget from rendering.
        if page_errors and not widget.widget_visible:
            detail = f"JavaScript exceptions observed: {page_errors[0].message[:200]}"
            logger.info("Diagnosis: JavaScript Runtime Error — %s", detail)
            return (
                RunStatus.FAILED,
                DiagnosisCategory.JAVASCRIPT_RUNTIME_ERROR,
                detail,
            )

        if console_error_count and not widget.widget_visible:
            detail = (
                f"{console_error_count} console error(s) and widget not visible."
            )
            logger.info("Diagnosis: JavaScript Runtime Error — %s", detail)
            return (
                RunStatus.FAILED,
                DiagnosisCategory.JAVASCRIPT_RUNTIME_ERROR,
                detail,
            )

        # Script downloaded but DOM detection failed → integration / selector.
        if widget.widget_script_status_200 and not widget.widget_in_dom:
            detail = (
                "Widget script downloaded but no matching DOM element was found. "
                "Selectors may need customization, or the embed is incomplete."
            )
            logger.info("Diagnosis: Customer Integration Problem — %s", detail)
            return (
                RunStatus.FAILED,
                DiagnosisCategory.CUSTOMER_INTEGRATION_PROBLEM,
                detail,
            )

        if widget.widget_in_dom and not widget.widget_visible:
            detail = "Widget element is in the DOM but not visible."
            logger.info("Diagnosis: Customer Integration Problem — %s", detail)
            return (
                RunStatus.FAILED,
                DiagnosisCategory.CUSTOMER_INTEGRATION_PROBLEM,
                detail,
            )

        # CORS signals even if other checks partially passed.
        if cors.likely_cors:
            detail = _cors_detail(cors)
            logger.info("Diagnosis: CORS — %s", detail)
            return RunStatus.FAILED, DiagnosisCategory.CORS, detail

        detail = "Widget validation failed; no more specific rule matched."
        if widget.notes:
            detail += " Notes: " + "; ".join(widget.notes)
        logger.info("Diagnosis: Unknown — %s", detail)
        return RunStatus.FAILED, DiagnosisCategory.UNKNOWN, detail


def _is_http_error(record: NetworkRequestRecord) -> bool:
    return record.status_code is not None and record.status_code >= 400


def _relates_to_widget(url: str, widget_script: str) -> bool:
    script_host = urlparse(widget_script).netloc.lower()
    url_host = urlparse(url).netloc.lower()
    if script_host and script_host == url_host:
        return True
    basename = urlparse(widget_script).path.split("/")[-1]
    return bool(basename) and basename in url


def _looks_like_cdn_failure(
    failures: list[NetworkRequestRecord],
    widget_script: str,
    page_errors: list[PageErrorRecord],
) -> bool:
    script_host = urlparse(widget_script).netloc.lower()
    host_is_cdn = any(hint in script_host for hint in _CDN_HOST_HINTS)

    for failure in failures:
        host = urlparse(failure.url).netloc.lower()
        if any(hint in host for hint in _CDN_HOST_HINTS):
            return True
        if failure.status_code in {403, 502, 503, 504} and (
            host_is_cdn or host == script_host
        ):
            return True

    for err in page_errors:
        if any(p.search(err.message) for p in _CDN_ERROR_HINTS):
            return True

    return False


def _cdn_detail(
    failures: list[NetworkRequestRecord],
    widget_script: str,
) -> str:
    if failures:
        return (
            f"CDN/widget asset failure for {widget_script}: "
            f"{_summarize_urls(failures)}"
        )
    return f"Likely CDN failure related to {widget_script}."


def _cors_detail(cors: CorsFindings) -> str:
    parts: list[str] = []
    if cors.console_cors_errors:
        parts.append(f"{len(cors.console_cors_errors)} CORS console error(s)")
    if cors.failed_options_requests:
        parts.append(f"{len(cors.failed_options_requests)} failed OPTIONS request(s)")
    if cors.missing_acao_headers:
        parts.append(
            f"{len(cors.missing_acao_headers)} response(s) missing "
            "Access-Control-Allow-Origin"
        )
    if cors.blocked_fetch_requests:
        parts.append(f"{len(cors.blocked_fetch_requests)} blocked fetch(es)")
    return "CORS issue detected: " + ", ".join(parts) if parts else "CORS issue detected."


def _summarize_urls(records: list[NetworkRequestRecord], limit: int = 3) -> str:
    bits: list[str] = []
    for record in records[:limit]:
        status = record.status_code if record.status_code is not None else "failed"
        reason = f"/{record.failure_reason}" if record.failure_reason else ""
        bits.append(f"{record.method} {record.url} [{status}{reason}]")
    extra = len(records) - limit
    if extra > 0:
        bits.append(f"...and {extra} more")
    return "; ".join(bits)
