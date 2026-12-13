# Cloud Cost Anomaly Agent

A Python CLI and MCP server for **synthetic data only**. It doesn't connect to
cloud billing or inspect real subscriptions. It generates a CSV, checks whether
the data is complete, flags unusual increases, and ranks what drove costs up.

## Quick start (PowerShell)

From the project directory, using Python 3.14 without activating the venv:

```powershell
& 'C:\Users\v-archanat\AppData\Local\Programs\Python\Python314\python.exe' -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install --no-deps -e .
.\.venv\Scripts\cost-anomaly.exe generate
.\.venv\Scripts\cost-anomaly.exe detect
.\.venv\Scripts\cost-anomaly.exe report --offline
.\.venv\Scripts\python.exe -m pytest
```

The CSV and Markdown report are written to `data\synthetic_costs.csv` and
`data\cost_report.md` (both ignored by Git). The default month is the most
recent **completed** calendar month according to the machine's local date.
Pass the same `--month YYYY-MM` to `generate`, `detect`, and `report` to
replay a specific period; `--seed` changes the background variation.

## How it works

1. **Generate.** Write 2,700 rows: 12 months x 15 fictional subscriptions x
   15 fictional services. The generator inserts three spend increases in the
   last month: Aurora Compute (`demo-sub-03`), Cedar Storage (`demo-sub-08`),
   and Ember Network (`demo-sub-12`).
2. **Check completeness.** The expected month and all 11 preceding months
   must each contain one valid row for every subscription/service pair. A
   missing file or month, missing rows, unexpected rows, or malformed
   data produces `HOLD`. `report` writes only a HOLD notice, replacing any
   previous report at that path. `detect` and `report` exit with code `2`
   on HOLD; neither calls a model when held.
3. **Detect.** Compare each pair's latest spend with the prior month's
   spend for the percentage change, and with the preceding 11 months'
   mean and sample standard deviation for the z-score. Flag an upward
   change only when it exceeds **both** `--mom-threshold` (default 30%)
   and `--z-threshold` (default 3). If prior cost is zero, any increase
   clears the percentage check. If the baseline is flat, a value above
   it clears the z-score check. In each case the undefined metric is shown
   as `n/a` (JSON `null`).
4. **Rank drivers.** Sum latest-minus-prior dollars across *all* pairs by
   subscription and by service, then sort positive net changes largest
   first. The Markdown report includes the top five in each group and the
   full anomaly table. `detect` returns JSON with currency in integer cents.

### Optional plain-English summary

The report uses a local template if no model key is set or if `--offline` is
passed. To use a model, set environment variables in the process running the
CLI and omit `--offline`:

| Provider | Required | Optional |
|---|---|---|
| OpenAI | `OPENAI_API_KEY` | `OPENAI_MODEL` (default `gpt-4o-mini`) |
| Azure OpenAI | `AZURE_OPENAI_API_KEY`, `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_DEPLOYMENT` | `AZURE_OPENAI_API_VERSION` (default `2024-10-21`) |

Complete Azure OpenAI configuration takes precedence. Only computed synthetic
summary figures are sent, not the CSV. The model cannot change the detection
results. The app does not load `.env` files.

### MCP (stdio)

Use the following `command` and `args` in your MCP client's server configuration:

```json
{
  "command": "C:\\Users\\v-archanat\\Projects\\cloud-cost-anomaly-agent\\.venv\\Scripts\\cost-anomaly.exe",
  "args": ["serve", "--input", "C:\\Users\\v-archanat\\Projects\\cloud-cost-anomaly-agent\\data\\synthetic_costs.csv"]
}
```

- `find_anomalies(mom_threshold=30, z_threshold=3)` returns the detected spikes.
- `top_cost_drivers(limit=5)` ranks subscriptions and services separately.

Both tools recheck file freshness on each call, return `HOLD` with a reason
when the data fails validation, and never call a model. Amounts are in
integer USD cents. Add `--month YYYY-MM` to the server args to pin a demo
period.

## License

[MIT](./LICENSE) (Archana Tripathi).
