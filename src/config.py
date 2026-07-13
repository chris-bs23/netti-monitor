"""Centralized configuration for the diagnostics tool."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT: Path = Path(__file__).resolve().parent.parent

DEFAULT_CUSTOMERS_FILE: Path = PROJECT_ROOT / "customers.json"
CUSTOMERS_EXAMPLE_FILE: Path = PROJECT_ROOT / "customers.example.json"
DEFAULT_RESULTS_DIR: Path = PROJECT_ROOT / "results"

DEFAULT_TIMEOUT_MS: int = 30_000
DEFAULT_STABILITY_WAIT_MS: int = 3_000
DEFAULT_BROWSER: str = "chromium"

SCREENSHOT_FILENAME: str = "screenshot.png"
TRACE_FILENAME: str = "trace.zip"
HAR_FILENAME: str = "har.har"
NETWORK_FILENAME: str = "network.json"
CONSOLE_FILENAME: str = "console.json"
PAGE_ERRORS_FILENAME: str = "page_errors.json"
SUMMARY_FILENAME: str = "summary.json"
REPORT_MD_FILENAME: str = "report.md"
REPORT_HTML_FILENAME: str = "report.html"
BATCH_SUMMARIES_DIRNAME: str = "summaries"
BATCH_SUMMARY_JSON_FILENAME: str = "summary.json"
BATCH_SUMMARY_MD_FILENAME: str = "summary.md"

# Netti mounts into #cb-popup (open shadow root). Override per customer as needed.
DEFAULT_WIDGET_SELECTORS: tuple[str, ...] = (
    "#cb-popup",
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
    """Runtime configuration for a diagnostics session."""

    customers_file: Path = DEFAULT_CUSTOMERS_FILE
    results_dir: Path = DEFAULT_RESULTS_DIR
    timeout_ms: int = DEFAULT_TIMEOUT_MS
    stability_wait_ms: int = DEFAULT_STABILITY_WAIT_MS
    headless: bool = True
    browser_name: str = DEFAULT_BROWSER
    widget_selectors: tuple[str, ...] = field(
        default_factory=lambda: DEFAULT_WIDGET_SELECTORS
    )
    customer_filter: str | None = None
