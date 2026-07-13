"""CLI entry point for netti-monitor.

::

    uv run python -m src
    uv run netti-monitor --customer customer-a --headed
"""

from __future__ import annotations

import argparse
import asyncio
import logging
from pathlib import Path

from rich.console import Console
from rich.table import Table

from src.config import (
    BATCH_SUMMARY_MD_FILENAME,
    CUSTOMERS_EXAMPLE_FILE,
    DEFAULT_CUSTOMERS_FILE,
    DEFAULT_RESULTS_DIR,
    DEFAULT_TIMEOUT_MS,
    AppConfig,
)
from src.models import DiagnosticResult, RunStatus
from src.runner import DiagnosticsRunner
from src.utils import filter_customers, load_customers, setup_logging

console = Console()


def build_parser() -> argparse.ArgumentParser:
    """Construct the argument parser for the diagnostics CLI."""
    parser = argparse.ArgumentParser(
        prog="netti-monitor",
        description=(
            "Diagnose chatbot widget loading issues by visiting customer "
            "websites with Playwright/Chromium."
        ),
    )
    parser.add_argument(
        "--customer",
        metavar="ID",
        help="Run a single customer id from customers.json",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--headless",
        action="store_true",
        help="Run Chromium headlessly (default)",
    )
    mode.add_argument(
        "--headed",
        action="store_true",
        help="Show the browser window while diagnosing",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_TIMEOUT_MS,
        metavar="MS",
        help=f"Navigation/action timeout in ms (default: {DEFAULT_TIMEOUT_MS})",
    )
    parser.add_argument(
        "--customers-file",
        type=Path,
        default=DEFAULT_CUSTOMERS_FILE,
        help=f"Path to customers JSON (default: {DEFAULT_CUSTOMERS_FILE.name})",
    )
    parser.add_argument(
        "--results-dir",
        type=Path,
        default=DEFAULT_RESULTS_DIR,
        help=f"Directory for run artifacts (default: {DEFAULT_RESULTS_DIR.name})",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Enable debug logging",
    )
    return parser


def _print_summary_table(results: list[DiagnosticResult]) -> None:
    """Render a Rich summary table of all customer runs."""
    table = Table(title="Diagnostics Summary", show_lines=False)
    table.add_column("Customer", style="cyan")
    table.add_column("Status")
    table.add_column("Diagnosis")
    table.add_column("Duration", justify="right")
    table.add_column("Artifacts")

    for result in results:
        status_style = "green" if result.status == RunStatus.PASSED else "red"
        table.add_row(
            result.customer.name,
            f"[{status_style}]{result.status.value}[/{status_style}]",
            result.diagnosis.value,
            f"{result.duration_ms} ms",
            result.run_dir or "—",
        )

    console.print()
    console.print(table)


async def async_main(argv: list[str] | None = None) -> int:
    """Async CLI driver. Returns a process exit code."""
    args = build_parser().parse_args(argv)
    setup_logging(logging.DEBUG if args.verbose else logging.INFO)

    config = AppConfig(
        customers_file=args.customers_file,
        results_dir=args.results_dir,
        timeout_ms=args.timeout,
        headless=not args.headed,
        customer_filter=args.customer,
    )

    try:
        customers = load_customers(config.customers_file)
        customers = filter_customers(customers, config.customer_filter)
    except FileNotFoundError as exc:
        console.print(f"[red]Configuration error:[/red] {exc}")
        console.print(
            f"Copy the example file first:\n"
            f"  [bold]cp {CUSTOMERS_EXAMPLE_FILE.name} {DEFAULT_CUSTOMERS_FILE.name}[/bold]"
        )
        return 2
    except ValueError as exc:
        console.print(f"[red]Configuration error:[/red] {exc}")
        return 2

    if not customers:
        console.print("[yellow]No customers to diagnose.[/yellow]")
        return 0

    console.print(
        f"Running diagnostics for [bold]{len(customers)}[/bold] customer(s) "
        f"(headless={config.headless}, timeout={config.timeout_ms}ms)"
    )

    results, summary_dir = await DiagnosticsRunner(config).run_all(customers)
    _print_summary_table(results)
    console.print(f"\nBatch summary: [bold]{summary_dir / BATCH_SUMMARY_MD_FILENAME}[/bold]")

    failed = sum(1 for r in results if r.status != RunStatus.PASSED)
    if failed:
        console.print(f"\n[red]{failed} run(s) did not pass.[/red]")
        return 1

    console.print("\n[green]All runs passed.[/green]")
    return 0


def cli() -> None:
    """Console-script entry point."""
    raise SystemExit(asyncio.run(async_main()))


def main() -> None:
    """Module entry point for ``python -m src`` / ``python main.py``."""
    cli()


if __name__ == "__main__":
    main()
