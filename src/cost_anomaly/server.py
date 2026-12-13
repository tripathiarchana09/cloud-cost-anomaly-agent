from dataclasses import asdict
from datetime import date
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from .data import ReportHold, latest_closed_month
from .detection import DEFAULT_MOM_THRESHOLD, DEFAULT_TOP_N, DEFAULT_Z_THRESHOLD, analyze


def create_server(path: Path, month: date | None = None) -> FastMCP:
    server = FastMCP("cost-anomaly")

    @server.tool()
    def find_anomalies(
        mom_threshold: float = DEFAULT_MOM_THRESHOLD,
        z_threshold: float = DEFAULT_Z_THRESHOLD,
    ) -> dict[str, object]:
        """Find synthetic cost spikes; amounts are integer USD cents."""
        target = month or latest_closed_month()
        try:
            result = analyze(path, target, mom_threshold, z_threshold)
        except ReportHold as error:
            return {"status": "HOLD", "month": target.isoformat()[:7], "reason": str(error)}
        return {
            "status": "READY", "month": result.month,
            "anomalies": [asdict(item) for item in result.anomalies],
        }

    @server.tool()
    def top_cost_drivers(limit: int = DEFAULT_TOP_N) -> dict[str, object]:
        """Rank positive net changes by subscription and by service in USD cents."""
        if limit < 1:
            raise ValueError("limit must be at least one")
        target = month or latest_closed_month()
        try:
            result = analyze(path, target)
        except ReportHold as error:
            return {"status": "HOLD", "month": target.isoformat()[:7], "reason": str(error)}
        return {
            "status": "READY", "month": result.month,
            "by_subscription": [asdict(item) for item in result.by_subscription[:limit]],
            "by_service": [asdict(item) for item in result.by_service[:limit]],
        }

    return server
