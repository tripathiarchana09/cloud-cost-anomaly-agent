import csv
import re
from datetime import date
from decimal import Decimal
from itertools import product
from pathlib import Path
from random import Random

DEFAULT_CSV = Path("data", "synthetic_costs.csv")
COLUMNS = ("month", "subscription", "service", "cost_usd")
SUBSCRIPTIONS = tuple(f"demo-sub-{number:02}" for number in range(1, 16))
SERVICES = (
    "Aurora Compute", "Brook Database", "Cedar Storage", "Drift Queue",
    "Ember Network", "Fern Cache", "Grove Search", "Harbor Metrics",
    "Iris Backup", "Juniper Containers", "Kite Gateway", "Lumen Analytics",
    "Maple Functions", "Nimbus Logs", "Orchid Archive",
)
PAIRS = tuple(product(SUBSCRIPTIONS, SERVICES))
PLANTED_SPIKES = {
    ("demo-sub-03", "Aurora Compute"): 120_000,
    ("demo-sub-08", "Cedar Storage"): 90_000,
    ("demo-sub-12", "Ember Network"): 60_000,
}

type MonthlyCosts = dict[str, dict[tuple[str, str], int]]


class ReportHold(RuntimeError):
    """The input is not ready for analysis."""


def _shift_month(month: date, offset: int) -> date:
    year, index = divmod(month.year * 12 + month.month - 1 + offset, 12)
    return date(year, index + 1, 1)


def latest_closed_month(today: date | None = None) -> date:
    return _shift_month(today or date.today(), -1)


def parse_month(value: str) -> date:
    if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", value):
        raise ValueError("month must be in YYYY-MM format")
    month = date.fromisoformat(f"{value}-01")
    _shift_month(month, -11)  # Ensure the full lookback exists.
    return month


def trailing_months(month: date) -> tuple[str, ...]:
    return tuple(_shift_month(month, offset).isoformat()[:7] for offset in range(-11, 1))


def generate_costs(path: Path, month: date, seed: int = 42) -> int:
    months = trailing_months(month)
    rng = Random(seed)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(COLUMNS)
        for label in months:
            for index, (subscription, service) in enumerate(PAIRS):
                sub_index, service_index = divmod(index, len(SERVICES))
                cents = 15_000 + 1_100 * sub_index + 750 * service_index
                cents += rng.randint(-600, 600)
                if label == months[-1]:
                    cents += PLANTED_SPIKES.get((subscription, service), 0)
                writer.writerow((label, subscription, service, f"{cents // 100}.{cents % 100:02}"))
    return len(months) * len(PAIRS)


def load_costs(path: Path, month: date) -> MonthlyCosts:
    months = trailing_months(month)
    expected_pairs = set(PAIRS)
    costs: MonthlyCosts = {}
    try:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.reader(stream, strict=True)
            if tuple(next(reader, ())) != COLUMNS:
                raise ReportHold(f"CSV header must be {', '.join(COLUMNS)}.")
            for row in reader:
                line = reader.line_num
                if len(row) != len(COLUMNS):
                    raise ReportHold(f"CSV line {line}: expected four fields.")
                label, subscription, service, amount = row
                pair = (subscription, service)
                try:
                    parse_month(label)
                except ValueError as error:
                    raise ReportHold(f"CSV line {line}: invalid month.") from error
                if pair not in expected_pairs:
                    raise ReportHold(f"CSV line {line}: subscription or service is not in the demo catalog.")
                if not re.fullmatch(r"[0-9]{1,9}(\.[0-9]{1,2})?", amount):
                    raise ReportHold(f"CSV line {line}: invalid USD amount (expected nonnegative cents precision).")
                monthly = costs.setdefault(label, {})
                if pair in monthly:
                    raise ReportHold(f"CSV line {line}: duplicate month, subscription, and service.")
                monthly[pair] = int(Decimal(amount) * 100)
    except FileNotFoundError as error:
        raise ReportHold("Synthetic cost CSV is missing; run generate first.") from error
    except (OSError, UnicodeError, csv.Error) as error:
        raise ReportHold(f"Could not read a valid synthetic CSV ({type(error).__name__}).") from error

    if months[-1] not in costs:
        raise ReportHold(f"Expected latest month {months[-1]} is missing.")
    for label in reversed(months):
        actual = len(costs.get(label, ()))
        if actual != len(PAIRS):
            raise ReportHold(f"{label} is incomplete: found {actual} of {len(PAIRS)} expected rows.")
    if costs.keys() - set(months):
        raise ReportHold(f"CSV has rows outside the expected {months[0]} to {months[-1]} window.")
    return costs
