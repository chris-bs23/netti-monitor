"""Pydantic models for customer config, diagnostics, and run summaries."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field, HttpUrl


class DiagnosisCategory(StrEnum):
    """Primary failure / success classification produced by the analyzer."""

    PASS = "PASS"
    CLOUDFRONT_CDN = "CloudFront / CDN"
    CORS = "CORS"
    JAVASCRIPT_RUNTIME_ERROR = "JavaScript Runtime Error"
    BACKEND_API_FAILURE = "Backend API Failure"
    CUSTOMER_INTEGRATION_PROBLEM = "Customer Integration Problem"
    UNKNOWN = "Unknown"


class RunStatus(StrEnum):
    """High-level outcome of a single customer diagnostics run."""

    PASSED = "PASSED"
    FAILED = "FAILED"
    ERROR = "ERROR"


class Customer(BaseModel):
    """A customer website to diagnose.

    Attributes:
        id: Stable machine-readable identifier used for result directories.
        name: Human-readable display name.
        url: Page URL that embeds the chatbot widget.
        widget_script: Expected CDN / script URL for the widget bundle.
        widget_selectors: Optional per-customer CSS selectors overriding defaults.
    """

    id: str
    name: str
    url: HttpUrl
    widget_script: str
    widget_selectors: list[str] | None = None


class ConsoleMessageRecord(BaseModel):
    """A single browser console message."""

    timestamp: datetime
    level: str
    text: str
    location: str | None = None


class PageErrorRecord(BaseModel):
    """An uncaught JavaScript exception on the page."""

    timestamp: datetime
    message: str
    stack: str | None = None
    source_file: str | None = None
    line: int | None = None
    column: int | None = None


class NetworkRequestRecord(BaseModel):
    """A captured network request / response pair."""

    url: str
    method: str
    resource_type: str
    request_headers: dict[str, str] = Field(default_factory=dict)
    response_headers: dict[str, str] = Field(default_factory=dict)
    status_code: int | None = None
    response_size: int | None = None
    timing: dict[str, float] | None = None
    redirect_chain: list[str] = Field(default_factory=list)
    failed: bool = False
    failure_reason: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


class PageLoadTiming(BaseModel):
    """High-level page load timing captured via Performance API."""

    navigation_start: float | None = None
    dom_content_loaded: float | None = None
    load_event_end: float | None = None
    duration_ms: float | None = None
    raw: dict[str, Any] = Field(default_factory=dict)


class NavigationTiming(BaseModel):
    """Navigation Timing Level 2 entries (or legacy fallback)."""

    entries: list[dict[str, Any]] = Field(default_factory=list)


class WidgetValidation(BaseModel):
    """Results of widget load / visibility checks.

    Detection heuristics are intentionally simple and overridable so they can
    be customized per customer without changing the collector pipeline.
    """

    page_loaded: bool = False
    widget_script_requested: bool = False
    widget_script_status_200: bool = False
    widget_script_executed: bool = False
    widget_in_dom: bool = False
    widget_visible: bool = False
    matched_selector: str | None = None
    notes: list[str] = Field(default_factory=list)

    @property
    def passed(self) -> bool:
        """Return True when the widget is considered successfully loaded."""
        return (
            self.page_loaded
            and self.widget_script_requested
            and self.widget_script_status_200
            and self.widget_in_dom
            and self.widget_visible
        )


class CorsFindings(BaseModel):
    """Signals that point toward a CORS-related failure."""

    console_cors_errors: list[str] = Field(default_factory=list)
    failed_options_requests: list[str] = Field(default_factory=list)
    missing_acao_headers: list[str] = Field(default_factory=list)
    blocked_fetch_requests: list[str] = Field(default_factory=list)

    @property
    def likely_cors(self) -> bool:
        """Return True when any CORS signal was observed."""
        return bool(
            self.console_cors_errors
            or self.failed_options_requests
            or self.missing_acao_headers
            or self.blocked_fetch_requests
        )


class RunSummary(BaseModel):
    """Machine-readable summary written to ``summary.json``."""

    customer: str
    customer_id: str
    url: str
    status: RunStatus
    diagnosis: DiagnosisCategory
    page_loaded: bool
    widget_downloaded: bool
    widget_visible: bool
    console_errors: int
    network_failures: int
    duration_ms: int
    browser_version: str
    run_timestamp: datetime
    diagnosis_detail: str | None = None


class BatchCustomerSummary(BaseModel):
    """One row in a batch run summary (all customers in a single CLI invocation)."""

    customer: str
    customer_id: str
    status: RunStatus
    diagnosis: DiagnosisCategory
    duration_ms: int
    artifacts: str | None = None
    diagnosis_detail: str | None = None


class BatchRunSummary(BaseModel):
    """Machine-readable summary for an entire multi-customer diagnostics run."""

    run_timestamp: datetime
    total: int
    passed: int
    failed: int
    results: list[BatchCustomerSummary]


class DiagnosticResult(BaseModel):
    """Full in-memory result for a single customer run."""

    customer: Customer
    run_timestamp: datetime
    browser_version: str
    duration_ms: int
    status: RunStatus
    diagnosis: DiagnosisCategory
    diagnosis_detail: str | None = None
    widget: WidgetValidation
    cors: CorsFindings
    console_messages: list[ConsoleMessageRecord] = Field(default_factory=list)
    page_errors: list[PageErrorRecord] = Field(default_factory=list)
    network_requests: list[NetworkRequestRecord] = Field(default_factory=list)
    page_load_timing: PageLoadTiming | None = None
    navigation_timing: NavigationTiming | None = None
    screenshot_path: str | None = None
    trace_path: str | None = None
    har_path: str | None = None
    run_dir: str | None = None
    error_message: str | None = None

    def to_summary(self) -> RunSummary:
        """Build the compact ``summary.json`` payload."""
        console_errors = sum(
            1 for m in self.console_messages if m.level in {"error", "assert"}
        )
        network_failures = sum(1 for r in self.network_requests if r.failed)
        return RunSummary(
            customer=self.customer.name,
            customer_id=self.customer.id,
            url=str(self.customer.url),
            status=self.status,
            diagnosis=self.diagnosis,
            page_loaded=self.widget.page_loaded,
            widget_downloaded=self.widget.widget_script_status_200,
            widget_visible=self.widget.widget_visible,
            console_errors=console_errors,
            network_failures=network_failures,
            duration_ms=self.duration_ms,
            browser_version=self.browser_version,
            run_timestamp=self.run_timestamp,
            diagnosis_detail=self.diagnosis_detail,
        )
