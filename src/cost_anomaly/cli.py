import argparse
import json
from dataclasses import asdict
from datetime import date
from pathlib import Path

from .data import DEFAULT_CSV, ReportHold, generate_costs, latest_closed_month, parse_month
from .detection import DEFAULT_MOM_THRESHOLD, DEFAULT_Z_THRESHOLD, analyze
from .reporting import DEFAULT_REPORT, SummaryError, render_report, summarize, write_report


def _month(value: str) -> date:
    try:
        return parse_month(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("expected a YYYY-MM month with an 11-month lookback") from error


def main() -> None:
    parser = argparse.ArgumentParser(description="Detect synthetic monthly cloud cost anomalies")
    commands = parser.add_subparsers(dest="command", required=True)
    generate = commands.add_parser("generate", help="generate 12 months of synthetic billing")
    detect = commands.add_parser("detect", help="print anomalies and drivers as JSON")
    report = commands.add_parser("report", help="write a Markdown report or a HOLD notice")
    serve = commands.add_parser("serve", help="start the FastMCP server over stdio")
    for command in (generate, detect, report, serve):
        command.add_argument("--month", type=_month, help="last month (YYYY-MM; default: last closed month)")
    for command in (detect, report, serve):
        command.add_argument("--input", type=Path, default=DEFAULT_CSV, help="synthetic cost CSV")
    for command in (detect, report):
        command.add_argument("--mom-threshold", type=float, default=DEFAULT_MOM_THRESHOLD)
        command.add_argument("--z-threshold", type=float, default=DEFAULT_Z_THRESHOLD)
    generate.add_argument("--output", type=Path, default=DEFAULT_CSV)
    generate.add_argument("--seed", type=int, default=42)
    report.add_argument("--output", type=Path, default=DEFAULT_REPORT)
    report.add_argument("--offline", action="store_true", help="use the template even if a key is set")
    args = parser.parse_args()
    month = args.month or latest_closed_month()

    try:
        if args.command == "generate":
            rows = generate_costs(args.output, month, args.seed)
            print(f"Wrote {rows} synthetic rows ending {month.isoformat()[:7]} to {args.output}")
        elif args.command == "serve":
            from .server import create_server

            create_server(args.input, args.month).run(transport="stdio")
        else:
            if args.command == "report" and args.input.resolve() == args.output.resolve():
                raise ValueError("report output must not overwrite the input CSV")
            try:
                result = analyze(args.input, month, args.mom_threshold, args.z_threshold)
            except ReportHold as error:
                label = month.isoformat()[:7]
                if args.command == "report":
                    write_report(args.output, f"# Synthetic cloud cost report: {label}\n\n**Status: HOLD**\n\n{error}\n")
                else:
                    print(json.dumps({"status": "HOLD", "month": label, "reason": str(error)}))
                parser.exit(2, f"HOLD: {error}\n")
            if args.command == "report":
                summary = summarize(result, offline=args.offline)
                write_report(args.output, render_report(result, summary))
                print(f"Wrote {args.output}: {len(result.anomalies)} anomalies for {result.month}")
            else:
                print(json.dumps({"status": "READY", **asdict(result)}, indent=2))
    except (OSError, ValueError, SummaryError) as error:
        parser.exit(1, f"cost-anomaly: {error}\n")


if __name__ == "__main__":
    main()
