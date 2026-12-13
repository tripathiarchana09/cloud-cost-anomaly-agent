from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from math import isfinite
from pathlib import Path
from statistics import mean, stdev

from .data import PAIRS, load_costs, trailing_months

DEFAULT_MOM_THRESHOLD = 30.0
DEFAULT_Z_THRESHOLD = 3.0
DEFAULT_TOP_N = 5


@dataclass(frozen=True)
class Anomaly:
    subscription: str
    service: str
    previous_cents: int
    current_cents: int
    delta_cents: int
    mom_pct: float | None
    z_score: float | None


@dataclass(frozen=True)
class Driver:
    name: str
    delta_cents: int


@dataclass(frozen=True)
class Analysis:
    month: str
    anomalies: tuple[Anomaly, ...]
    by_subscription: tuple[Driver, ...]
    by_service: tuple[Driver, ...]


def _rank(totals: dict[str, int]) -> tuple[Driver, ...]:
    return tuple(
        Driver(name, change)
        for name, change in sorted(totals.items(), key=lambda item: (-item[1], item[0]))
        if change > 0
    )


def analyze(
    path: Path,
    month: date,
    mom_threshold: float = DEFAULT_MOM_THRESHOLD,
    z_threshold: float = DEFAULT_Z_THRESHOLD,
) -> Analysis:
    if any(not isfinite(value) or value < 0 for value in (mom_threshold, z_threshold)):
        raise ValueError("thresholds must be finite and nonnegative")
    costs = load_costs(path, month)
    *history, latest = trailing_months(month)
    anomalies = []
    by_subscription: dict[str, int] = defaultdict(int)
    by_service: dict[str, int] = defaultdict(int)
    for subscription, service in PAIRS:
        pair = (subscription, service)
        baseline = [costs[label][pair] for label in history]
        previous, current = baseline[-1], costs[latest][pair]
        change = current - previous
        by_subscription[subscription] += change
        by_service[service] += change
        if change <= 0:
            continue
        mom_pct = 100 * change / previous if previous else None
        if mom_pct is not None and mom_pct <= mom_threshold:
            continue
        average = mean(baseline)
        spread = stdev(baseline)
        z_score = (current - average) / spread if spread else None
        exceeds_z_threshold = current > average if z_score is None else z_score > z_threshold
        if exceeds_z_threshold:
            anomalies.append(
                Anomaly(subscription, service, previous, current, change, mom_pct, z_score)
            )

    anomalies.sort(key=lambda item: (-item.delta_cents, item.subscription, item.service))
    return Analysis(latest, tuple(anomalies), _rank(by_subscription), _rank(by_service))
