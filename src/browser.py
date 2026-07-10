"""Playwright browser session management with per-customer isolation.

Each customer run gets a fresh Chromium process, context, tracing session, and
HAR recording. Extending to Firefox/WebKit later should only require changing
``browser_name`` in :class:`~src.config.AppConfig` and the launcher mapping.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from playwright.async_api import (
    Browser,
    BrowserContext,
    Page,
    Playwright,
    async_playwright,
)

from src.config import AppConfig, HAR_FILENAME, TRACE_FILENAME

logger = logging.getLogger(__name__)


@dataclass
class BrowserSession:
    """Active Playwright session for a single customer run.

    Attributes:
        playwright: Top-level Playwright driver.
        browser: Launched browser instance.
        context: Isolated browser context (cookies, storage, etc.).
        page: Primary page used for navigation and diagnostics.
        browser_version: Reported browser version string.
        trace_path: Destination for the Playwright trace zip.
        har_path: Destination for the HAR archive.
    """

    playwright: Playwright
    browser: Browser
    context: BrowserContext
    page: Page
    browser_version: str
    trace_path: Path
    har_path: Path


def _launch_kwargs(config: AppConfig) -> dict[str, Any]:
    """Build keyword arguments for ``browser_type.launch``."""
    return {
        "headless": config.headless,
    }


@asynccontextmanager
async def browser_session(
    config: AppConfig,
    run_dir: Path,
) -> AsyncIterator[BrowserSession]:
    """Launch an isolated Chromium session with tracing and HAR enabled.

    The context manager guarantees cleanup even when diagnostics fail mid-run.

    Args:
        config: Runtime configuration.
        run_dir: Directory where ``trace.zip`` and ``har.har`` will be written.

    Yields:
        A fully initialized :class:`BrowserSession`.
    """
    run_dir.mkdir(parents=True, exist_ok=True)
    trace_path = run_dir / TRACE_FILENAME
    har_path = run_dir / HAR_FILENAME

    playwright = await async_playwright().start()
    browser: Browser | None = None
    context: BrowserContext | None = None

    try:
        browser_type = getattr(playwright, config.browser_name, None)
        if browser_type is None:
            raise ValueError(
                f"Unsupported browser '{config.browser_name}'. "
                "Supported today: chromium (firefox/webkit reserved for later)."
            )

        logger.info(
            "Launching %s (headless=%s)",
            config.browser_name,
            config.headless,
        )
        browser = await browser_type.launch(**_launch_kwargs(config))
        browser_version = browser.version

        context = await browser.new_context(
            ignore_https_errors=False,
            record_har_path=str(har_path),
            record_har_mode="full",
            viewport={"width": 1440, "height": 900},
        )
        context.set_default_timeout(config.timeout_ms)
        context.set_default_navigation_timeout(config.timeout_ms)

        await context.tracing.start(
            screenshots=True,
            snapshots=True,
            sources=True,
            title=f"netti-monitor-{run_dir.name}",
        )

        page = await context.new_page()
        session = BrowserSession(
            playwright=playwright,
            browser=browser,
            context=context,
            page=page,
            browser_version=browser_version,
            trace_path=trace_path,
            har_path=har_path,
        )
        logger.debug("Browser session ready (version=%s)", browser_version)
        yield session
    finally:
        # Stop tracing before closing the context so the zip is flushed.
        if context is not None:
            try:
                await context.tracing.stop(path=str(trace_path))
                logger.debug("Trace saved to %s", trace_path)
            except Exception:
                logger.exception("Failed to stop Playwright tracing")

            try:
                await context.close()
            except Exception:
                logger.exception("Failed to close browser context")

        if browser is not None:
            try:
                await browser.close()
            except Exception:
                logger.exception("Failed to close browser")

        try:
            await playwright.stop()
        except Exception:
            logger.exception("Failed to stop Playwright")
