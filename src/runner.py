"""Orchestrates per-customer diagnostics runs end-to-end."""

from __future__ import annotations

import logging
import time
from datetime import datetime
from pathlib import Path

from src.analyzer import Analyzer
from src.browser import browser_session
from src.collector import DiagnosticsCollector
from src.config import SCREENSHOT_FILENAME, AppConfig
from src.models import (
    CorsFindings,
    Customer,
    DiagnosisCategory,
    DiagnosticResult,
    RunStatus,
    WidgetValidation,
)
from src.reporter import Reporter
from src.utils import ensure_dir, run_timestamp_slug, utc_now

logger = logging.getLogger(__name__)


class DiagnosticsRunner:
    """Run widget diagnostics for one or more customers sequentially."""

    def __init__(self, config: AppConfig) -> None:
        self._config = config
        self._analyzer = Analyzer()
        self._reporter = Reporter()

    async def run_all(
        self, customers: list[Customer]
    ) -> tuple[list[DiagnosticResult], Path]:
        """Diagnose each customer in isolation and write a batch summary.

        Returns:
            ``(results, summary_dir)`` where ``summary_dir`` is
            ``results/summaries/<timestamp>/``.
        """
        batch_started = utc_now()
        results: list[DiagnosticResult] = []
        for customer in customers:
            logger.info("=" * 60)
            logger.info("Starting diagnostics for %s (%s)", customer.name, customer.id)
            result = await self.run_customer(customer)
            results.append(result)
            logger.info(
                "Finished %s → %s / %s",
                customer.id,
                result.status.value,
                result.diagnosis.value,
            )

        summary_dir = self._reporter.write_batch_summary(
            results, self._config.results_dir, batch_started
        )
        logger.info("Run summary: %s", summary_dir)
        return results, summary_dir

    async def run_customer(self, customer: Customer) -> DiagnosticResult:
        """Run a full isolated diagnostics pass for a single customer."""
        run_timestamp = utc_now()
        run_dir = self._prepare_run_dir(customer.id, run_timestamp)
        started = time.perf_counter()

        try:
            async with browser_session(self._config, run_dir) as session:
                collector = DiagnosticsCollector(
                    session.page, customer, self._config
                )
                page_loaded = await collector.navigate_and_wait()
                page_timing = await collector.collect_page_timing()
                nav_timing = await collector.collect_navigation_timing()
                widget = await collector.validate_widget(page_loaded)
                cors = collector.detect_cors()

                screenshot_ok = False
                try:
                    await session.page.screenshot(
                        path=str(run_dir / SCREENSHOT_FILENAME),
                        full_page=True,
                    )
                    screenshot_ok = True
                except Exception:
                    logger.exception("Failed to capture screenshot")

                duration_ms = int((time.perf_counter() - started) * 1000)
                console_errors = sum(
                    1
                    for m in collector.console_messages
                    if m.level in {"error", "assert"}
                )
                status, diagnosis, detail = self._analyzer.analyze(
                    widget=widget,
                    cors=cors,
                    network_requests=collector.network_requests,
                    page_errors=collector.page_errors,
                    console_error_count=console_errors,
                    widget_script=customer.widget_script,
                )

                result = DiagnosticResult(
                    customer=customer,
                    run_timestamp=run_timestamp,
                    browser_version=session.browser_version,
                    duration_ms=duration_ms,
                    status=status,
                    diagnosis=diagnosis,
                    diagnosis_detail=detail,
                    widget=widget,
                    cors=cors,
                    console_messages=collector.console_messages,
                    page_errors=collector.page_errors,
                    network_requests=collector.network_requests,
                    page_load_timing=page_timing,
                    navigation_timing=nav_timing,
                    screenshot_path=SCREENSHOT_FILENAME if screenshot_ok else None,
                    trace_path=session.trace_path.name,
                    har_path=session.har_path.name,
                    run_dir=str(run_dir),
                )
        except Exception as exc:
            logger.exception("Hard failure diagnosing %s", customer.id)
            duration_ms = int((time.perf_counter() - started) * 1000)
            result = DiagnosticResult(
                customer=customer,
                run_timestamp=run_timestamp,
                browser_version="unknown",
                duration_ms=duration_ms,
                status=RunStatus.ERROR,
                diagnosis=DiagnosisCategory.UNKNOWN,
                diagnosis_detail=f"Runner error: {exc}",
                widget=WidgetValidation(),
                cors=CorsFindings(),
                error_message=str(exc),
                run_dir=str(run_dir),
            )

        self._reporter.write_artifacts(result, run_dir)
        return result

    def _prepare_run_dir(self, customer_id: str, run_timestamp: datetime) -> Path:
        """Create ``results/<customer-id>/<timestamp>/``."""
        run_dir = (
            self._config.results_dir / customer_id / run_timestamp_slug(run_timestamp)
        )
        ensure_dir(run_dir)
        logger.info("Run directory: %s", run_dir)
        return run_dir
