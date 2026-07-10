"""Playwright browser session management with per-customer isolation."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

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
    """Active Playwright session for a single customer run."""

    playwright: Playwright
    browser: Browser
    context: BrowserContext
    page: Page
    browser_version: str
    trace_path: Path
    har_path: Path


@asynccontextmanager
async def browser_session(
    config: AppConfig,
    run_dir: Path,
) -> AsyncIterator[BrowserSession]:
    """Launch an isolated Chromium session with tracing and HAR enabled."""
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
                "Supported today: chromium."
            )

        logger.info(
            "Launching %s (headless=%s)",
            config.browser_name,
            config.headless,
        )
        browser = await browser_type.launch(headless=config.headless)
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
        yield BrowserSession(
            playwright=playwright,
            browser=browser,
            context=context,
            page=page,
            browser_version=browser_version,
            trace_path=trace_path,
            har_path=har_path,
        )
    finally:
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
