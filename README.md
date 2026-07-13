# Netti Monitor

Local Playwright diagnostics for intermittent chatbot widget loading issues on customer sites.

## Setup

```bash
uv sync
uv run playwright install chromium
cp customers.example.json customers.json   # then edit with real customers
```

On Linux you may also need: `uv run playwright install-deps chromium`

`customers.json` is gitignored. Use `customers.example.json` as the template.

## Usage

```bash
uv run python -m src
uv run python -m src --customer etna --headed --timeout 30000
uv run python -m src -v
uv run netti-monitor --customer etna
```

## Output

```text
results/<customer-id>/<YYYY-MM-DD_HHMMSS>/
  screenshot.png  trace.zip  har.har
  network.json  console.json  page_errors.json  summary.json
  report.md  report.html

results/summaries/<YYYY-MM-DD_HHMMSS>/
  summary.json   # all customers in this CLI run
  summary.md     # same overview as the terminal table
```

```bash
uv run playwright show-trace results/<customer-id>/<timestamp>/trace.zip
```

## Layout

| Module | Role |
| --- | --- |
| `src/main.py` | CLI |
| `src/config.py` | Settings |
| `src/models.py` | Pydantic models |
| `src/browser.py` | Isolated Chromium sessions |
| `src/collector.py` | Console / network / widget checks |
| `src/analyzer.py` | Failure classification |
| `src/reporter.py` | Artifacts + reports |
| `src/runner.py` | Orchestration |
| `src/utils.py` | Shared helpers |
