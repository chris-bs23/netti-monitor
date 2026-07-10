# Netti Monitor

Local browser diagnostics tool for investigating intermittent chatbot widget loading issues on customer websites.

It launches a real Chromium browser via Playwright, visits each configured customer page in isolation, captures console/network/timing data, validates that the widget loaded, classifies likely failure causes (CORS, CDN, JS errors, etc.), and writes a full artifact bundle plus an engineer-readable report.

## Requirements

- Python 3.12+
- [uv](https://docs.astral.sh/uv/)

## Setup

From the project root:

```bash
# Install Python dependencies
uv sync

# Install Chromium for Playwright (required once per machine / venv)
uv run playwright install chromium
```

On Linux you may also need OS dependencies:

```bash
uv run playwright install-deps chromium
```

## Configuration

Copy the example file and edit it with real customer sites:

```bash
cp customers.example.json customers.json
```

`customers.json` is gitignored so local customer URLs stay on your machine.

```json
[
  {
    "id": "customer-a",
    "name": "Customer A",
    "url": "https://example.com",
    "widget_script": "https://cdn.example.com/widget.js",
    "widget_selectors": [
      "#cb-popup"
    ]
  }
]
```

Optional per-customer `widget_selectors` override the default DOM detection selectors in `src/config.py`. For Netti embeds, `#cb-popup` is the usual host element.
## Usage

```bash
# Diagnose all customers in customers.json (headless)
uv run python -m src.main

# Single customer, visible browser, custom timeout
uv run python -m src.main --customer customer-a --headed --timeout 30000

# Explicit headless (default)
uv run python -m src.main --headless

# Verbose logging
uv run python -m src.main -v
```

You can also use the console script after sync:

```bash
uv run netti-monitor --customer customer-a
```

## Output

Each run writes artifacts under:

```text
results/<customer-id>/<YYYY-MM-DD_HHMMSS>/
  screenshot.png
  trace.zip
  har.har
  network.json
  console.json
  page_errors.json
  summary.json
  report.md
  report.html
```

Open `report.md` (or `report.html`) for a human summary. Use Playwright's trace viewer for deep debugging:

```bash
uv run playwright show-trace results/<customer-id>/<timestamp>/trace.zip
```

## Architecture

| Module | Role |
| --- | --- |
| `src/main.py` | CLI |
| `src/config.py` | Centralized settings |
| `src/models.py` | Pydantic models |
| `src/browser.py` | Isolated Playwright sessions (trace + HAR) |
| `src/collector.py` | Console / network / timing / widget checks |
| `src/analyzer.py` | Rule-based failure classification |
| `src/reporter.py` | JSON + Markdown + HTML artifacts |
| `src/runner.py` | Per-customer orchestration |
| `src/utils.py` | Logging, I/O, URL helpers |

The design leaves room for later additions (Firefox/WebKit, video, retries, parallel runs, dashboards) without rewriting the core pipeline.
