"""Shared helpers: logging, paths, JSON I/O, and customer loading."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from pydantic import ValidationError

from src.models import Customer

logger = logging.getLogger(__name__)


def setup_logging(level: int = logging.INFO) -> None:
    """Configure process-wide logging."""
    logging.basicConfig(
        level=level,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        force=True,
    )


def utc_now() -> datetime:
    """Return the current UTC time as a timezone-aware datetime."""
    return datetime.now(timezone.utc)


def run_timestamp_slug(when: datetime | None = None) -> str:
    """Format a timestamp for result directory names (``YYYY-MM-DD_HHMMSS``)."""
    return (when or utc_now()).strftime("%Y-%m-%d_%H%M%S")


def ensure_dir(path: Path) -> Path:
    """Create a directory (and parents) if needed; return ``path``."""
    path.mkdir(parents=True, exist_ok=True)
    return path


def write_json(path: Path, data: Any) -> None:
    """Serialize ``data`` to pretty-printed JSON (supports Pydantic models)."""
    if hasattr(data, "model_dump"):
        payload = data.model_dump(mode="json")
    elif isinstance(data, list) and data and hasattr(data[0], "model_dump"):
        payload = [item.model_dump(mode="json") for item in data]
    else:
        payload = data

    path.write_text(
        json.dumps(payload, indent=2, default=str, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    logger.debug("Wrote JSON artifact: %s", path)


def load_customers(path: Path) -> list[Customer]:
    """Load and validate customer definitions from a JSON file.

    Raises:
        FileNotFoundError: If the file does not exist.
        ValueError: If the JSON is invalid or fails schema validation.
    """
    if not path.exists():
        raise FileNotFoundError(f"Customers file not found: {path}")

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in {path}: {exc}") from exc

    if not isinstance(raw, list):
        raise ValueError(f"Expected a JSON array in {path}, got {type(raw).__name__}")

    customers: list[Customer] = []
    for index, item in enumerate(raw):
        try:
            customers.append(Customer.model_validate(item))
        except ValidationError as exc:
            raise ValueError(
                f"Invalid customer at index {index} in {path}: {exc}"
            ) from exc

    logger.info("Loaded %d customer(s) from %s", len(customers), path)
    return customers


def filter_customers(
    customers: list[Customer],
    customer_id: str | None,
) -> list[Customer]:
    """Optionally filter to a single customer id."""
    if customer_id is None:
        return customers

    matched = [c for c in customers if c.id == customer_id]
    if not matched:
        available = ", ".join(c.id for c in customers) or "(none)"
        raise ValueError(
            f"No customer with id '{customer_id}'. Available: {available}"
        )
    return matched


def script_url_matches(request_url: str, widget_script: str) -> bool:
    """Return True if a network request URL corresponds to the widget script."""
    if widget_script in request_url or request_url.rstrip("/") == widget_script.rstrip("/"):
        return True

    req = urlparse(request_url)
    script = urlparse(widget_script)
    basename = script.path.rsplit("/", 1)[-1]
    if not basename:
        return False

    same_host = not script.netloc or req.netloc.lower() == script.netloc.lower()
    return same_host and req.path.rstrip("/").endswith(basename)


_CORS_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"cors", re.IGNORECASE),
    re.compile(r"access-control-allow-origin", re.IGNORECASE),
    re.compile(r"blocked by cors policy", re.IGNORECASE),
    re.compile(r"cross-origin", re.IGNORECASE),
)


def looks_like_cors_message(text: str) -> bool:
    """Heuristic: does a console / error string look CORS-related?"""
    return any(pattern.search(text) for pattern in _CORS_PATTERNS)


def header_get(headers: dict[str, str], name: str) -> str | None:
    """Case-insensitive header lookup."""
    target = name.lower()
    for key, value in headers.items():
        if key.lower() == target:
            return value
    return None
