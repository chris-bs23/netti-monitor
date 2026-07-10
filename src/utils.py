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
    """Configure structured logging for the CLI process.

    Args:
        level: Root logging level (default ``INFO``).
    """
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
    """Format a timestamp for use in result directory names.

    Args:
        when: Instant to format; defaults to now (UTC).

    Returns:
        A filesystem-safe slug like ``2026-07-10_193000``.
    """
    moment = when or utc_now()
    return moment.strftime("%Y-%m-%d_%H%M%S")


def ensure_dir(path: Path) -> Path:
    """Create a directory (and parents) if it does not exist.

    Args:
        path: Directory to create.

    Returns:
        The same path, for chaining.
    """
    path.mkdir(parents=True, exist_ok=True)
    return path


def write_json(path: Path, data: Any) -> None:
    """Serialize ``data`` to pretty-printed JSON.

    Args:
        path: Destination file.
        data: JSON-serializable object (Pydantic models are dumped automatically).
    """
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

    Args:
        path: Path to ``customers.json``.

    Returns:
        Validated list of :class:`Customer` models.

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
            raise ValueError(f"Invalid customer at index {index} in {path}: {exc}") from exc

    logger.info("Loaded %d customer(s) from %s", len(customers), path)
    return customers


def filter_customers(customers: list[Customer], customer_id: str | None) -> list[Customer]:
    """Optionally filter the customer list to a single id.

    Args:
        customers: Full customer list.
        customer_id: When set, only the matching customer is returned.

    Returns:
        Filtered customer list.

    Raises:
        ValueError: If ``customer_id`` is set but no match is found.
    """
    if customer_id is None:
        return customers

    matched = [c for c in customers if c.id == customer_id]
    if not matched:
        available = ", ".join(c.id for c in customers) or "(none)"
        raise ValueError(
            f"No customer with id '{customer_id}'. Available: {available}"
        )
    return matched


def urls_match(left: str, right: str) -> bool:
    """Compare two URLs loosely (scheme/host/path, ignoring query/fragment noise).

    Args:
        left: First URL.
        right: Second URL.

    Returns:
        True when the URLs refer to the same resource for matching purposes.
    """
    a = urlparse(left)
    b = urlparse(right)
    if a.netloc.lower() != b.netloc.lower():
        return False
    # Normalize trailing slashes on the path.
    path_a = a.path.rstrip("/") or "/"
    path_b = b.path.rstrip("/") or "/"
    return path_a == path_b or left.rstrip("/") == right.rstrip("/") or right in left or left in right


def script_url_matches(request_url: str, widget_script: str) -> bool:
    """Return True if a network request URL corresponds to the widget script.

    Matching is intentionally permissive: exact match, path suffix, or
    containment of the configured script URL.

    Args:
        request_url: Observed request URL.
        widget_script: Configured widget script URL.
    """
    if urls_match(request_url, widget_script):
        return True
    # Fall back to basename match (handles cache-busting query strings).
    req_path = urlparse(request_url).path
    script_path = urlparse(widget_script).path
    if script_path and req_path.endswith(script_path.split("/")[-1]):
        req_host = urlparse(request_url).netloc.lower()
        script_host = urlparse(widget_script).netloc.lower()
        if not script_host or req_host == script_host:
            return True
    return widget_script in request_url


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
    """Case-insensitive header lookup.

    Args:
        headers: Header map.
        name: Header name to find.

    Returns:
        Header value, or ``None`` if absent.
    """
    target = name.lower()
    for key, value in headers.items():
        if key.lower() == target:
            return value
    return None
