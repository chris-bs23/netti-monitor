"""Centralized configuration for the diagnostics tool.

All tunables live here so callers (CLI, future dashboards, etc.) can override
defaults without scattering magic numbers through the codebase.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

# Project root is one level above the ``src`` package.
PROJECT_ROOT: Path = Path(__file__).resolve().parent.parent

DEFAULT_CUSTOMERS_FILE: Path = PROJECT_ROOT / "customers.json"
DEFAULT_RESULTS_DIR: Path = PROJECT_ROOT / "results"

# Default navigation / wait timeouts in milliseconds.
DEFAULT_TIMEOUT_MS: int = 30_000
DEFAULT_STABILITY_WAIT_MS: int = 3_000

# Chromium is the only browser used today; the field exists so Firefox/WebKit
# can be added later without changing call sites.
DEFAULT_BROWSER: str = "chromium"

# Artifact filenames written into each run directory.
SCREENSHOT_FILENAME: str = "screenshot.png"
TRACE_FILENAME: str = "trace.zip"
HAR_FILENAME: str = "har.har"
NETWORK_FILENAME: str = "network.json"
CONSOLE_FILENAME: str = "console.json"
PAGE_ERRORS_FILENAME: str = "page_errors.json"
SUMMARY_FILENAME: str = "summary.json"
REPORT_MD_FILENAME: str = "report.md"
REPORT_HTML_FILENAME: str = "report.html"

# CSS / attribute selectors used for best-effort widget DOM detection.
# Override or extend these when customer embeds use different markup.
DEFAULT_WIDGET_SELECTORS: tuple[str, ...] = (
    "#cb-popup",  # Netti shadow-DOM host created by chatbot-init.js
    "[data-netti-widget]",
    "[data-chatbot-widget]",
    "#netti-widget",
    "#chatbot-widget",
    ".netti-widget",
    ".chatbot-widget",
    "iframe[src*='widget']",
    "iframe[src*='chat']",
    "iframe[src*='bot']",
)


@dataclass(frozen=True)
class AppConfig:
    """Runtime configuration for a diagnostics session.

    Attributes:
        customers_file: Path to the JSON file listing customers to diagnose.
        results_dir: Root directory where per-customer run artifacts are stored.
        timeout_ms: Navigation and action timeout in milliseconds.
        stability_wait_ms: Extra wait after load before collecting diagnostics.
        headless: Whether to run Chromium without a visible window.
        browser_name: Playwright browser channel name (``chromium``, etc.).
        widget_selectors: CSS selectors tried when locating the widget in the DOM.
        customer_filter: Optional customer id; when set, only that customer runs.
    """

    customers_file: Path = DEFAULT_CUSTOMERS_FILE
    results_dir: Path = DEFAULT_RESULTS_DIR
    timeout_ms: int = DEFAULT_TIMEOUT_MS
    stability_wait_ms: int = DEFAULT_STABILITY_WAIT_MS
    headless: bool = True
    browser_name: str = DEFAULT_BROWSER
    widget_selectors: tuple[str, ...] = field(default_factory=lambda: DEFAULT_WIDGET_SELECTORS)
    customer_filter: str | None = None
