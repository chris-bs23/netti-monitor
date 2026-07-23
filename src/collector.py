"""Diagnostics collection: console, network, timing, and widget validation.

Event listeners are attached before navigation so early script errors and
requests are not missed. Widget detection is deliberately heuristic and
selector-driven so it can be customized per customer later.
"""

from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import urlparse

from playwright.async_api import ConsoleMessage, Page, Request, Response

from src.config import AppConfig
from src.models import (
    ConsoleMessageRecord,
    CorsFindings,
    Customer,
    NavigationTiming,
    NetworkRequestRecord,
    PageErrorRecord,
    PageLoadTiming,
    WidgetValidation,
)
from src.utils import (
    header_get,
    looks_like_cors_message,
    script_url_matches,
    utc_now,
)

logger = logging.getLogger(__name__)

# Chromium net errors that often clear on a quick retry (VPN/Wi-Fi flaps, etc.).
_TRANSIENT_NAV_ERRORS: tuple[str, ...] = (
    "ERR_NETWORK_CHANGED",
    "ERR_INTERNET_DISCONNECTED",
    "ERR_NETWORK_IO_SUSPENDED",
    "ERR_CONNECTION_RESET",
    "ERR_CONNECTION_ABORTED",
    "ERR_CONNECTION_CLOSED",
    "ERR_SOCKET_NOT_CONNECTED",
)
_NAVIGATION_MAX_ATTEMPTS = 3
_NAVIGATION_RETRY_DELAY_MS = 1_000

# Patterns that suggest a script executed (best-effort console / global checks).
_WIDGET_EXECUTION_HINTS: tuple[re.Pattern[str], ...] = (
    re.compile(r"widget", re.IGNORECASE),
    re.compile(r"chatbot", re.IGNORECASE),
    re.compile(r"netti", re.IGNORECASE),
)


class DiagnosticsCollector:
    """Attaches Playwright listeners and gathers a full diagnostics snapshot.

    The collector is stateful for the duration of a single page visit. Create a
    new instance per customer run to keep isolation clean.
    """

    def __init__(self, page: Page, customer: Customer, config: AppConfig) -> None:
        """Initialize the collector and register event handlers.

        Args:
            page: Playwright page to instrument.
            customer: Customer whose site is being diagnosed.
            config: Runtime configuration (timeouts, default selectors).
        """
        self._page = page
        self._customer = customer
        self._config = config

        self.console_messages: list[ConsoleMessageRecord] = []
        self.page_errors: list[PageErrorRecord] = []
        self.network_requests: list[NetworkRequestRecord] = []

        # Keyed by Playwright Request object id for correlating response/failure.
        self._pending: dict[int, NetworkRequestRecord] = {}

        self._attach_listeners()

    def _attach_listeners(self) -> None:
        """Register console, pageerror, request, response, and requestfailed handlers."""
        self._page.on("console", self._on_console)
        self._page.on("pageerror", self._on_page_error)
        self._page.on("request", self._on_request)
        self._page.on("response", self._on_response)
        self._page.on("requestfailed", self._on_request_failed)

    def _on_console(self, message: ConsoleMessage) -> None:
        """Capture a console message."""
        location: str | None = None
        try:
            loc = message.location
            if loc:
                url = loc.get("url") or ""
                line = loc.get("lineNumber")
                column = loc.get("columnNumber")
                if url:
                    location = f"{url}:{line}:{column}"
        except Exception:
            location = None

        record = ConsoleMessageRecord(
            timestamp=utc_now(),
            level=message.type,
            text=message.text,
            location=location,
        )
        self.console_messages.append(record)
        logger.debug("Console [%s]: %s", record.level, record.text[:200])

    def _on_page_error(self, error: Any) -> None:
        """Capture an uncaught JavaScript exception."""
        message = str(error)
        stack: str | None = getattr(error, "stack", None)
        if stack is None and hasattr(error, "stack"):
            stack = str(error.stack)

        source_file, line, column = _parse_stack_frame(stack or message)
        record = PageErrorRecord(
            timestamp=utc_now(),
            message=message,
            stack=stack if isinstance(stack, str) else None,
            source_file=source_file,
            line=line,
            column=column,
        )
        self.page_errors.append(record)
        logger.debug("Page error: %s", message[:200])

    def _on_request(self, request: Request) -> None:
        """Start tracking a network request."""
        record = NetworkRequestRecord(
            url=request.url,
            method=request.method,
            resource_type=request.resource_type,
            request_headers=dict(request.headers),
            redirect_chain=_redirect_chain(request),
            started_at=utc_now(),
        )
        self._pending[id(request)] = record
        self.network_requests.append(record)

    async def _on_response(self, response: Response) -> None:
        """Attach response metadata to the matching request record."""
        request = response.request
        record = self._pending.get(id(request))
        if record is None:
            # Response without a prior request event — create a minimal record.
            record = NetworkRequestRecord(
                url=response.url,
                method=request.method,
                resource_type=request.resource_type,
                request_headers=dict(request.headers),
                started_at=utc_now(),
            )
            self.network_requests.append(record)
            self._pending[id(request)] = record

        record.status_code = response.status
        record.response_headers = dict(response.headers)
        record.finished_at = utc_now()
        record.redirect_chain = _redirect_chain(request)

        try:
            body = await response.body()
            record.response_size = len(body)
        except Exception:
            # Body may be unavailable for redirects, opaque responses, etc.
            record.response_size = None

        try:
            timing = request.timing
            if timing:
                record.timing = {k: float(v) for k, v in timing.items()}
        except Exception:
            record.timing = None

    def _on_request_failed(self, request: Request) -> None:
        """Mark a request as failed and record the failure reason."""
        record = self._pending.get(id(request))
        if record is None:
            record = NetworkRequestRecord(
                url=request.url,
                method=request.method,
                resource_type=request.resource_type,
                request_headers=dict(request.headers),
                started_at=utc_now(),
            )
            self.network_requests.append(record)
            self._pending[id(request)] = record

        record.failed = True
        record.failure_reason = request.failure
        record.finished_at = utc_now()
        logger.debug("Request failed: %s (%s)", request.url, request.failure)

    async def navigate_and_wait(self) -> bool:
        """Navigate to the customer URL and wait for the page to stabilize.

        Transient Chromium network errors (e.g. ``ERR_NETWORK_CHANGED``) are
        retried a few times before the run is marked as a navigation failure.

        Returns:
            True if navigation completed without raising; False on failure.
        """
        url = str(self._customer.url)
        logger.info("Navigating to %s", url)

        last_error: Exception | None = None
        for attempt in range(1, _NAVIGATION_MAX_ATTEMPTS + 1):
            try:
                response = await self._page.goto(
                    url,
                    wait_until="domcontentloaded",
                    timeout=self._config.timeout_ms,
                )
                # Prefer networkidle when possible, but don't fail the run if it
                # never settles (chat widgets often keep long-polling).
                try:
                    await self._page.wait_for_load_state(
                        "networkidle",
                        timeout=min(self._config.timeout_ms, 15_000),
                    )
                except Exception:
                    logger.debug(
                        "networkidle not reached; continuing after stability wait"
                    )

                await self._page.wait_for_timeout(self._config.stability_wait_ms)
                if response is None:
                    logger.warning("Navigation returned no response for %s", url)
                    return False
                if attempt > 1:
                    logger.info(
                        "Navigation succeeded on attempt %s/%s",
                        attempt,
                        _NAVIGATION_MAX_ATTEMPTS,
                    )
                logger.info("Page loaded with HTTP %s", response.status)
                return True
            except Exception as exc:
                last_error = exc
                if (
                    attempt < _NAVIGATION_MAX_ATTEMPTS
                    and _is_transient_navigation_error(exc)
                ):
                    logger.warning(
                        "Transient navigation error for %s (attempt %s/%s): %s",
                        url,
                        attempt,
                        _NAVIGATION_MAX_ATTEMPTS,
                        exc,
                    )
                    await self._page.wait_for_timeout(_NAVIGATION_RETRY_DELAY_MS)
                    continue
                logger.exception("Navigation failed for %s", url)
                return False

        if last_error is not None:
            logger.error("Navigation failed for %s after retries: %s", url, last_error)
        return False

    async def collect_page_timing(self) -> PageLoadTiming:
        """Read Performance Timing / Navigation Timing from the page."""
        try:
            raw: dict[str, Any] = await self._page.evaluate(
                """() => {
                    const nav = performance.getEntriesByType('navigation')[0];
                    if (nav) {
                        return {
                            type: 'navigation',
                            navigationStart: 0,
                            domContentLoaded: nav.domContentLoadedEventEnd,
                            loadEventEnd: nav.loadEventEnd,
                            duration: nav.duration,
                            entry: JSON.parse(JSON.stringify(nav)),
                        };
                    }
                    const t = performance.timing;
                    return {
                        type: 'legacy',
                        navigationStart: t.navigationStart,
                        domContentLoaded: t.domContentLoadedEventEnd - t.navigationStart,
                        loadEventEnd: t.loadEventEnd - t.navigationStart,
                        duration: t.loadEventEnd - t.navigationStart,
                        entry: {
                            navigationStart: t.navigationStart,
                            domContentLoadedEventEnd: t.domContentLoadedEventEnd,
                            loadEventEnd: t.loadEventEnd,
                        },
                    };
                }"""
            )
            return PageLoadTiming(
                navigation_start=raw.get("navigationStart"),
                dom_content_loaded=raw.get("domContentLoaded"),
                load_event_end=raw.get("loadEventEnd"),
                duration_ms=raw.get("duration"),
                raw=raw,
            )
        except Exception:
            logger.exception("Failed to collect page load timing")
            return PageLoadTiming()

    async def collect_navigation_timing(self) -> NavigationTiming:
        """Collect all navigation performance entries."""
        try:
            entries: list[dict[str, Any]] = await self._page.evaluate(
                """() => performance.getEntriesByType('navigation')
                    .map(e => JSON.parse(JSON.stringify(e)))"""
            )
            return NavigationTiming(entries=entries)
        except Exception:
            logger.exception("Failed to collect navigation timing")
            return NavigationTiming()

    async def validate_widget(self, page_loaded: bool) -> WidgetValidation:
        """Run widget download / DOM / visibility checks.

        Args:
            page_loaded: Whether navigation succeeded.

        Returns:
            Populated :class:`WidgetValidation` result.
        """
        result = WidgetValidation(page_loaded=page_loaded)
        script = self._customer.widget_script

        matching = [
            r
            for r in self.network_requests
            if script_url_matches(r.url, script)
        ]
        result.widget_script_requested = bool(matching)
        if not matching:
            result.notes.append(f"Widget script not requested: {script}")
        else:
            ok = any(r.status_code == 200 and not r.failed for r in matching)
            result.widget_script_status_200 = ok
            if not ok:
                statuses = [f"{r.status_code}/{r.failure_reason}" for r in matching]
                result.notes.append(f"Widget script did not return 200: {statuses}")

        # Best-effort: script tag present or console hints suggesting execution.
        result.widget_script_executed = await self._detect_script_execution(script)
        if not result.widget_script_executed:
            result.notes.append("Could not confirm widget script execution (best-effort)")

        selectors = (
            self._customer.widget_selectors
            or list(self._config.widget_selectors)
        )
        matched_selector, visible = await self._detect_widget_in_dom(selectors)
        result.widget_in_dom = matched_selector is not None
        result.widget_visible = visible
        result.matched_selector = matched_selector
        if matched_selector is None:
            result.notes.append(
                f"Widget not found in DOM with selectors: {selectors}"
            )
        elif not visible:
            result.notes.append(
                f"Widget found via '{matched_selector}' but not visible"
            )

        return result

    async def _detect_script_execution(self, script_url: str) -> bool:
        """Best-effort check that the widget script ran.

        Looks for a matching ``<script src>`` in the DOM and/or console messages
        that mention the widget.
        """
        try:
            present: bool = await self._page.evaluate(
                """(scriptUrl) => {
                    const scripts = Array.from(document.scripts);
                    return scripts.some(s => s.src && s.src.includes(
                        scriptUrl.split('/').pop().split('?')[0]
                    ));
                }""",
                script_url,
            )
            if present:
                return True
        except Exception:
            logger.debug("Script tag probe failed", exc_info=True)

        for msg in self.console_messages:
            if any(p.search(msg.text) for p in _WIDGET_EXECUTION_HINTS):
                return True
        return False

    async def _detect_widget_in_dom(
        self,
        selectors: list[str],
    ) -> tuple[str | None, bool]:
        """Try each selector until a matching element is found.

        Visibility checks pierce open shadow roots. Netti mounts into a host
        like ``#cb-popup`` whose light-DOM box can be empty while the UI inside
        the shadow tree is clearly on screen — Playwright's host-level
        ``is_visible()`` alone would false-negative those cases.

        Returns:
            Tuple of (matched_selector, is_visible). Selector is ``None`` when
            nothing matched.
        """
        for selector in selectors:
            try:
                locator = self._page.locator(selector).first
                count = await locator.count()
                if count == 0:
                    continue
                visible = await self._is_widget_visible(selector)
                logger.info("Widget matched selector '%s' (visible=%s)", selector, visible)
                return selector, visible
            except Exception:
                logger.debug("Selector probe failed for %s", selector, exc_info=True)
                continue
        return None, False

    async def _is_widget_visible(self, selector: str) -> bool:
        """Return True if the host or any open-shadow descendant paints on screen."""
        try:
            return bool(
                await self._page.evaluate(
                    """(selector) => {
                        const host = document.querySelector(selector);
                        if (!host) return false;

                        const paints = (node) => {
                            if (!(node instanceof Element)) return false;
                            const style = getComputedStyle(node);
                            if (
                                style.display === 'none'
                                || style.visibility === 'hidden'
                                || Number(style.opacity) === 0
                            ) {
                                return false;
                            }
                            const rect = node.getBoundingClientRect();
                            return rect.width > 0 && rect.height > 0;
                        };

                        const walk = (root) => {
                            if (root instanceof Element && paints(root)) return true;
                            for (const child of root.querySelectorAll('*')) {
                                if (paints(child)) return true;
                                if (child.shadowRoot && walk(child.shadowRoot)) {
                                    return true;
                                }
                            }
                            return false;
                        };

                        return paints(host)
                            || (host.shadowRoot ? walk(host.shadowRoot) : false)
                            || walk(host);
                    }""",
                    selector,
                )
            )
        except Exception:
            logger.debug(
                "Shadow-aware visibility probe failed for %s",
                selector,
                exc_info=True,
            )
            try:
                return await self._page.locator(selector).first.is_visible()
            except Exception:
                return False

    def detect_cors(self) -> CorsFindings:
        """Inspect console and network data for CORS-related signals."""
        findings = CorsFindings()

        for msg in self.console_messages:
            if looks_like_cors_message(msg.text):
                findings.console_cors_errors.append(msg.text)

        for err in self.page_errors:
            if looks_like_cors_message(err.message):
                findings.console_cors_errors.append(err.message)

        for req in self.network_requests:
            if req.method.upper() == "OPTIONS" and (
                req.failed or (req.status_code is not None and req.status_code >= 400)
            ):
                findings.failed_options_requests.append(req.url)

            # Cross-origin XHR/fetch without ACAO on an error/opaque response.
            if (
                req.resource_type in {"fetch", "xhr"}
                and req.status_code is not None
                and not req.failed
            ):
                if _is_cross_origin(str(self._customer.url), req.url):
                    acao = header_get(req.response_headers, "access-control-allow-origin")
                    if acao is None and req.status_code >= 200:
                        # Only flag when the response looks like it should have
                        # CORS headers for a browser client (API-ish paths).
                        if _looks_like_api(req.url):
                            findings.missing_acao_headers.append(req.url)

            if req.failed and req.failure_reason:
                reason = req.failure_reason.lower()
                if "cors" in reason or "access-control" in reason:
                    findings.blocked_fetch_requests.append(
                        f"{req.url} ({req.failure_reason})"
                    )
                elif req.resource_type in {"fetch", "xhr"} and looks_like_cors_message(
                    req.failure_reason
                ):
                    findings.blocked_fetch_requests.append(
                        f"{req.url} ({req.failure_reason})"
                    )

        # Console CORS errors often accompany failed fetches without a clear
        # failure_reason string — correlate by mentioning blocked requests.
        for msg in findings.console_cors_errors:
            if "fetch" in msg.lower() or "xmlhttprequest" in msg.lower():
                findings.blocked_fetch_requests.append(msg)

        return findings


def _is_transient_navigation_error(exc: BaseException) -> bool:
    """Return True when Chromium reports a likely flaky network error."""
    message = str(exc)
    return any(token in message for token in _TRANSIENT_NAV_ERRORS)


def _redirect_chain(request: Request) -> list[str]:
    """Walk ``redirected_from`` links and return the chain of URLs."""
    chain: list[str] = []
    current = request.redirected_from
    while current is not None:
        chain.append(current.url)
        current = current.redirected_from
    chain.reverse()
    return chain


def _parse_stack_frame(
    text: str,
) -> tuple[str | None, int | None, int | None]:
    """Extract file / line / column from a typical JS stack string."""
    # Examples:
    #   at foo (https://cdn.example.com/widget.js:12:34)
    #   https://cdn.example.com/widget.js:12:34
    match = re.search(
        r"(?P<file>https?://[^\s\)]+?):(?P<line>\d+):(?P<col>\d+)",
        text,
    )
    if not match:
        return None, None, None
    return (
        match.group("file"),
        int(match.group("line")),
        int(match.group("col")),
    )


def _is_cross_origin(page_url: str, request_url: str) -> bool:
    """Return True when the request origin differs from the page origin."""
    page = urlparse(page_url)
    req = urlparse(request_url)
    return (page.scheme, page.netloc.lower()) != (req.scheme, req.netloc.lower())


def _looks_like_api(url: str) -> bool:
    """Heuristic for API-ish endpoints that typically need CORS headers."""
    path = urlparse(url).path.lower()
    return any(
        token in path
        for token in ("/api/", "/v1/", "/v2/", "/graphql", "/chat", "/widget")
    )
