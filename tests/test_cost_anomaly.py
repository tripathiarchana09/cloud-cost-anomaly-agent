import csv
import json
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import anyio
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from cost_anomaly import cli, reporting
from cost_anomaly.data import ReportHold, generate_costs, latest_closed_month
from cost_anomaly.detection import analyze
from cost_anomaly.reporting import render_report, summarize

MONTH = date(2026, 2, 1)
EXPECTED = [
    ("demo-sub-03", "Aurora Compute"),
    ("demo-sub-08", "Cedar Storage"),
    ("demo-sub-12", "Ember Network"),
]


@pytest.fixture(autouse=True)
def clear_model_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "OPENAI_API_KEY", "OPENAI_MODEL", "AZURE_OPENAI_API_KEY",
        "AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_DEPLOYMENT", "AZURE_OPENAI_API_VERSION",
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def costs(tmp_path: Path) -> Path:
    path = tmp_path / "synthetic.csv"
    assert generate_costs(path, MONTH) == 2700
    return path


def _read_rows(path: Path) -> list[list[str]]:
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.reader(stream))


def _write_rows(path: Path, rows: list[list[str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        csv.writer(stream).writerows(rows)


def test_finds_exactly_the_three_planted_spikes_and_ranks_drivers(costs: Path) -> None:
    result = analyze(costs, MONTH)
    assert result.month == "2026-02"
    assert [(item.subscription, item.service) for item in result.anomalies] == EXPECTED
    for item in result.anomalies:
        assert item.mom_pct is not None and item.mom_pct > 30
        assert item.z_score is not None and item.z_score > 3
    for drivers, expected in ((result.by_subscription, 0), (result.by_service, 1)):
        assert [item.name for item in drivers[:3]] == [pair[expected] for pair in EXPECTED]
        assert [item.delta_cents for item in drivers] == sorted(
            (item.delta_cents for item in drivers), reverse=True
        )
    assert not analyze(costs, MONTH, mom_threshold=10_000).anomalies
    assert not analyze(costs, MONTH, z_threshold=1_000).anomalies


@pytest.mark.parametrize(
    ("damage", "reason"),
    [
        ("latest", "Expected latest month 2026-02 is missing"),
        ("latest_row", "2026-02 is incomplete: found 224 of 225"),
        ("prior_row", "2026-01 is incomplete: found 224 of 225"),
        ("duplicate", "duplicate month"),
        ("invalid", "invalid USD amount"),
    ],
)
def test_freshness_guard(costs: Path, damage: str, reason: str) -> None:
    rows = _read_rows(costs)
    if damage == "latest":
        rows = [row for row in rows if row[0] != "2026-02"]
    elif damage == "latest_row":
        rows.pop()
    elif damage == "prior_row":
        rows.pop(next(index for index, row in enumerate(rows) if row[0] == "2026-01"))
    elif damage == "duplicate":
        rows.append(rows[-1])
    else:
        rows[-1][-1] = "NaN"
    _write_rows(costs, rows)
    with pytest.raises(ReportHold, match=reason):
        analyze(costs, MONTH)


def test_report_replaces_old_ready_report_with_hold_without_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    report = tmp_path / "report.md"
    report.write_text("**Status: READY**\n", encoding="utf-8")
    monkeypatch.setattr(cli, "summarize", MagicMock(side_effect=AssertionError("unexpected model summary")))
    monkeypatch.setattr(sys, "argv", [
        "cost-anomaly", "report", "--month", "2026-02",
        "--input", str(tmp_path / "missing.csv"), "--output", str(report),
    ])
    with pytest.raises(SystemExit) as exited:
        cli.main()
    assert exited.value.code == 2
    result = report.read_text(encoding="utf-8")
    assert "**Status: HOLD**" in result and "Synthetic cost CSV is missing" in result
    assert "READY" not in result and "## Anomalies" not in result


def test_offline_report_includes_spikes_and_both_driver_tables(costs: Path) -> None:
    result = analyze(costs, MONTH)
    report = render_report(result, summarize(result))
    assert "**Status: READY**" in report
    assert "Flagged 3 increases in synthetic costs." in report
    assert all(f"| {subscription} | {service} |" in report for subscription, service in EXPECTED)
    assert "### By subscription" in report and "### By service" in report


@pytest.mark.parametrize("provider", ["OpenAI", "AzureOpenAI"])
def test_optional_model_only_receives_detector_summary(
    costs: Path, monkeypatch: pytest.MonkeyPatch, provider: str
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "fake-test-key")
    if provider == "AzureOpenAI":
        monkeypatch.setenv("AZURE_OPENAI_API_KEY", "fake-azure-test-key")
        monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://example.invalid")
        monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT", "fake-deployment")
    model = MagicMock()
    openai_factory, azure_factory = MagicMock(return_value=model), MagicMock(return_value=model)
    monkeypatch.setattr(reporting, "OpenAI", openai_factory)
    monkeypatch.setattr(reporting, "AzureOpenAI", azure_factory)
    create = model.chat.completions.create
    create.return_value = SimpleNamespace(choices=[
        SimpleNamespace(message=SimpleNamespace(content="Three synthetic costs increased.")),
    ])
    result = analyze(costs, MONTH)
    assert "Flagged 3 increases" in summarize(result, offline=True)
    create.assert_not_called()
    assert summarize(result) == "Three synthetic costs increased."
    used = azure_factory if provider == "AzureOpenAI" else openai_factory
    unused = openai_factory if provider == "AzureOpenAI" else azure_factory
    used.assert_called_once()
    unused.assert_not_called()
    request = create.call_args.kwargs
    assert request["model"] == ("fake-deployment" if provider == "AzureOpenAI" else "gpt-4o-mini")
    payload = json.loads(request["messages"][1]["content"])
    assert set(payload) == {"month", "anomaly_count", "largest_anomaly", "by_subscription", "by_service"}
    assert payload["anomaly_count"] == 3 and payload["largest_anomaly"]["service"] == "Aurora Compute"
    assert len(payload["by_subscription"]) == len(payload["by_service"]) == 3


def test_last_closed_month_handles_january() -> None:
    assert latest_closed_month(date(2026, 1, 5)) == date(2025, 12, 1)


def test_mcp_tools_return_ready_or_hold(costs: Path) -> None:
    async def run() -> None:
        params = StdioServerParameters(
            command=sys.executable,
            args=[
                "-m", "cost_anomaly.cli", "serve", "--month", "2026-02",
                "--input", str(costs),
            ],
        )
        with anyio.fail_after(20):
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    assert {tool.name for tool in (await session.list_tools()).tools} == {
                        "find_anomalies", "top_cost_drivers",
                    }
                    response = await session.call_tool("find_anomalies")
                    assert not response.isError
                    result = response.structuredContent
                    assert result is not None and result["status"] == "READY"
                    assert [(row["subscription"], row["service"]) for row in result["anomalies"]] == EXPECTED
                    response = await session.call_tool("top_cost_drivers", {"limit": 1})
                    assert not response.isError
                    result = response.structuredContent
                    assert result is not None and result["status"] == "READY"
                    subscription, = result["by_subscription"]
                    service, = result["by_service"]
                    assert (subscription["name"], service["name"]) == EXPECTED[0]

                    _write_rows(costs, _read_rows(costs)[:1])
                    for tool in ("find_anomalies", "top_cost_drivers"):
                        response = await session.call_tool(tool)
                        assert not response.isError
                        result = response.structuredContent
                        assert result is not None and result["status"] == "HOLD"
                        assert set(result) == {"status", "month", "reason"}

    anyio.run(run)
