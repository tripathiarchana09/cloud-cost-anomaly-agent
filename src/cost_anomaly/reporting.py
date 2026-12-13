import json
import os
from dataclasses import asdict
from pathlib import Path

from openai import AzureOpenAI, OpenAI, OpenAIError

from .detection import DEFAULT_TOP_N, Analysis, Driver

DEFAULT_REPORT = Path("data", "cost_report.md")


class SummaryError(RuntimeError):
    """A configured model did not produce a usable summary."""


def usd(cents: int) -> str:
    return f"${cents / 100:,.2f}"


def _template(analysis: Analysis) -> str:
    count = len(analysis.anomalies)
    if not count:
        return "No increases in synthetic costs crossed both thresholds."
    biggest = analysis.anomalies[0]
    return (
        f"Flagged {count} {'increase' if count == 1 else 'increases'} in synthetic costs. "
        f"The largest jump was {biggest.service} on {biggest.subscription}, "
        f"up {usd(biggest.delta_cents)} from the prior month."
    )


def _model() -> tuple[OpenAI, str] | None:
    azure_key = os.getenv("AZURE_OPENAI_API_KEY")
    endpoint = os.getenv("AZURE_OPENAI_ENDPOINT")
    deployment = os.getenv("AZURE_OPENAI_DEPLOYMENT")
    if azure_key and endpoint and deployment:
        return AzureOpenAI(
            api_key=azure_key,
            azure_endpoint=endpoint,
            api_version=os.getenv("AZURE_OPENAI_API_VERSION") or "2024-10-21",
            timeout=30,
        ), deployment
    if key := os.getenv("OPENAI_API_KEY"):
        return OpenAI(api_key=key, timeout=30), os.getenv("OPENAI_MODEL") or "gpt-4o-mini"
    if azure_key:
        raise SummaryError("Set AZURE_OPENAI_ENDPOINT and AZURE_OPENAI_DEPLOYMENT or use --offline.")
    return None


def summarize(analysis: Analysis, *, offline: bool = False) -> str:
    try:
        config = None if offline else _model()
        if config is None:
            return _template(analysis)
        client, model = config
        with client:
            result = client.chat.completions.create(
                model=model,
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "Summarize these synthetic cloud costs in at most three plain-English "
                            "sentences with no markup. All money fields are in USD cents; display "
                            "them as dollars. Describe the observed changes, not their causes."
                        ),
                    },
                    {
                        "role": "user",
                        "content": json.dumps({
                            "month": analysis.month,
                            "anomaly_count": len(analysis.anomalies),
                            "largest_anomaly": asdict(analysis.anomalies[0]) if analysis.anomalies else None,
                            "by_subscription": [asdict(item) for item in analysis.by_subscription[:3]],
                            "by_service": [asdict(item) for item in analysis.by_service[:3]],
                        }),
                    },
                ],
            )
    except OpenAIError as error:
        raise SummaryError(f"Model request failed ({type(error).__name__}); retry or use --offline.") from error
    content = result.choices[0].message.content if result.choices else None
    if not content or not content.strip():
        raise SummaryError("The model returned no summary; retry or use --offline.")
    return " ".join(content.split())


def _driver_table(heading: str, drivers: tuple[Driver, ...]) -> list[str]:
    table = [f"### By {heading}", "", "| Name | Net increase |", "|---|---:|"]
    table.extend(f"| {item.name} | {usd(item.delta_cents)} |" for item in drivers[:DEFAULT_TOP_N])
    return table if drivers else table + ["| No net increases | - |"]


def render_report(analysis: Analysis, summary: str) -> str:
    lines = [
        f"# Synthetic cloud cost report: {analysis.month}",
        "",
        "**Status: READY**",
        "",
        summary,
        "",
        "## Anomalies",
        "",
        "| Subscription | Service | Prior | Current | Increase | MoM | Z-score |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for item in analysis.anomalies:
        mom = "n/a (zero prior)" if item.mom_pct is None else f"{item.mom_pct:.1f}%"
        z_score = "n/a (flat baseline)" if item.z_score is None else f"{item.z_score:.2f}"
        lines.append(
            f"| {item.subscription} | {item.service} | {usd(item.previous_cents)} | "
            f"{usd(item.current_cents)} | {usd(item.delta_cents)} | {mom} | {z_score} |"
        )
    if not analysis.anomalies:
        lines.append("| No anomalies | - | - | - | - | - | - |")
    lines += ["", "## Top cost drivers", ""]
    lines += _driver_table("subscription", analysis.by_subscription)
    lines += [""]
    lines += _driver_table("service", analysis.by_service)
    return "\n".join(lines) + "\n"


def write_report(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
