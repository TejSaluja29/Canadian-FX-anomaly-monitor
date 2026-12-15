"""Read-only warehouse access and deterministic FX workbench calculations."""
from __future__ import annotations

import csv
import io
import math
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

import duckdb

from src.series_catalog import SERIES

CURRENCIES = tuple(s[2:5] for s, spec in SERIES.items() if spec.category == "fx")
HORIZONS = (5, 21, 63, 126)
ECONOMIC_SERIES = tuple(s for s, spec in SERIES.items() if spec.category != "fx")
ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = ROOT / "data" / "canada_fx.duckdb"


@dataclass(frozen=True)
class Rate:
    day: date
    value: float
    daily_return: float | None
    volatility: float | None
    anomaly: bool | None
    severity: float | None


@dataclass(frozen=True)
class Indicator:
    series: str
    day: date
    value: float
    return_pct: float | None
    change_pp: float | None


@dataclass(frozen=True)
class Snapshot:
    rates: dict[str, tuple[Rate, ...]]
    indicators: dict[str, Indicator]

    @property
    def as_of(self) -> date:
        return max(rows[-1].day for rows in self.rates.values())


def load_snapshot(path: Path = DEFAULT_DB) -> Snapshot:
    """Read only published facts, within a single consistent transaction."""
    if not path.is_file():
        raise FileNotFoundError("Warehouse missing. Run the pipeline or configure artifact sync.")
    with duckdb.connect(str(path), read_only=True) as con:
        con.execute("BEGIN TRANSACTION")
        rates = con.execute("""
            SELECT series_id, observation_date, source_value, daily_return_pct,
                   rolling_stddev_30, anomaly_flag, severity_sd
            FROM main.fact_currency_risk
            QUALIFY row_number() OVER (
                PARTITION BY series_id ORDER BY observation_date DESC
            ) <= 127
            ORDER BY series_id, observation_date
        """).fetchall()
        indicators = con.execute("""
            SELECT series_id, observation_date, source_value, period_return_pct, period_change_pp
            FROM main.fact_market_observation WHERE category <> 'fx'
            QUALIFY row_number() OVER (
                PARTITION BY series_id ORDER BY observation_date DESC
            ) = 1
        """).fetchall()
        con.execute("COMMIT")
    grouped = {c: [] for c in CURRENCIES}
    for sid, day, value, daily, vol, flag, severity in rates:
        c = sid[2:5]
        if c not in grouped or not math.isfinite(value) or value <= 0:
            raise ValueError("Invalid published currency rates.")
        grouped[c].append(Rate(day, value, daily, vol, flag, severity))
    econ = {sid: Indicator(sid, day, value, rel, pp) for sid, day, value, rel, pp in indicators}
    if any(not v for v in grouped.values()) or set(econ) != set(ECONOMIC_SERIES):
        raise ValueError("Expanded warehouse is incomplete. Run the current pipeline.")
    return Snapshot({c: tuple(v) for c, v in grouped.items()}, econ)


def past_rate(snapshot: Snapshot, currency: str, observations: int) -> Rate:
    points = snapshot.rates[currency]
    if observations < 0 or observations >= len(points):
        raise ValueError(f"{currency}: insufficient history for {observations} observations.")
    return points[-1-observations]


def movement(snapshot: Snapshot, currency: str, observations: int = 5) -> dict:
    latest, prior = past_rate(snapshot, currency, 0), past_rate(snapshot, currency, observations)
    return {"currency": currency, "from_date": prior.day.isoformat(), "to_date": latest.day.isoformat(),
            "from_rate": prior.value, "to_rate": latest.value,
            "return_pct": (latest.value / prior.value - 1) * 100,
            "observations": observations, "daily_return_pct": latest.daily_return,
            "prior_30_return_sd_pct": latest.volatility, "anomaly_flag": latest.anomaly,
            "severity_sd": latest.severity}


def decimal(value) -> Decimal:
    try:
        result = Decimal(str(value))
    except (ValueError, ArithmeticError):
        raise ValueError("Invalid numeric input.") from None
    if not result.is_finite():
        raise ValueError("Invalid numeric input.")
    return result


@dataclass(frozen=True)
class Position:
    currency: str
    direction: str
    amount: Decimal
    budget_rate: Decimal

    @classmethod
    def create(cls, currency, direction, amount, budget_rate):
        a, b = decimal(amount), decimal(budget_rate)
        if currency not in CURRENCIES or direction not in {"Payable", "Receivable"}:
            raise ValueError("Invalid currency or cash flow type.")
        if not 0 <= a <= Decimal("1000000000000") or not 0 < b <= Decimal("1000000"):
            raise ValueError("Amount or budget rate outside the supported range.")
        return cls(currency, direction, a, b)


@dataclass(frozen=True)
class Result:
    position: Position
    latest_day: date
    latest_rate: Decimal
    reference_day: date | None
    reference_rate: Decimal
    shock_pct: Decimal
    current: Decimal
    reference: Decimal
    scenario: Decimal
    variance: Decimal
    impact: Decimal

    @property
    def sign(self) -> int:
        return 1 if self.position.direction == "Receivable" else -1


@dataclass(frozen=True)
class Book:
    rows: tuple[Result, ...]
    payables: Decimal
    receivables: Decimal
    net: Decimal
    reference: Decimal
    scenario: Decimal
    variance: Decimal
    impact: Decimal

    def contributions(self) -> dict[str, Decimal]:
        return {c: sum((r.impact for r in self.rows if r.position.currency == c), Decimal(0))
                for c in dict.fromkeys(r.position.currency for r in self.rows)}


def calculate_book(snapshot: Snapshot, positions: list[Position], shocks: dict,
                   basis: str = "Budget rate", horizon: int = 21) -> Book:
    if basis not in {"Budget rate", "Historical rate"} or horizon not in HORIZONS:
        raise ValueError("Invalid comparison basis.")
    if len(positions) > 50:
        raise ValueError("Maximum 50 positions.")
    rows = []
    for original in positions:
        p = Position.create(original.currency, original.direction, original.amount, original.budget_rate)
        now = past_rate(snapshot, p.currency, 0)
        reference = past_rate(snapshot, p.currency, horizon) if basis == "Historical rate" else None
        ref_rate = decimal(reference.value) if reference else p.budget_rate
        current_rate = decimal(now.value)
        shock = decimal(shocks.get(p.currency, 0))
        if not -50 <= shock <= 50:
            raise ValueError("Scenario shocks must be between -50% and +50%.")
        current, prior = p.amount * current_rate, p.amount * ref_rate
        scenario = current * (1 + shock / 100)
        sign = 1 if p.direction == "Receivable" else -1
        rows.append(Result(p, now.day, current_rate, reference.day if reference else None, ref_rate,
                           shock, current, prior, scenario, sign * (current - prior), sign * (scenario-current)))
    total = lambda f: sum((f(r) for r in rows), Decimal(0))
    return Book(tuple(rows), total(lambda r: r.current if r.sign < 0 else 0),
                total(lambda r: r.current if r.sign > 0 else 0), total(lambda r: r.sign*r.current),
                total(lambda r: r.sign*r.reference), total(lambda r: r.sign*r.scenario),
                total(lambda r: r.variance), total(lambda r: r.impact))


def historical_impact(snapshot: Snapshot, positions: list[Position], currency: str, horizon: int = 5) -> Decimal:
    current, old = past_rate(snapshot, currency, 0), past_rate(snapshot, currency, horizon)
    return sum((p.amount * (decimal(current.value)-decimal(old.value)) *
                (1 if p.direction == "Receivable" else -1)
                for p in positions if p.currency == currency), Decimal(0))


def export_csv(book: Book, basis: str) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["currency", "direction", "foreign_amount", "budget_rate", "latest_date", "latest_rate",
                     "reference_basis", "reference_date", "reference_rate", "reference_cad", "latest_cad",
                     "variance_cash_flow_cad", "shock_pct", "scenario_cad", "scenario_cash_flow_impact_cad"])
    for r in book.rows:
        writer.writerow([r.position.currency, r.position.direction, r.position.amount, r.position.budget_rate,
                         r.latest_day, r.latest_rate, basis, r.reference_day or "", r.reference_rate,
                         f"{r.reference:.2f}", f"{r.current:.2f}", f"{r.variance:.2f}", r.shock_pct,
                         f"{r.scenario:.2f}", f"{r.impact:.2f}"])
    return out.getvalue()


def evidence(snapshot: Snapshot, currency: str, book: Book | None = None,
             basis: str = "Budget rate", horizon: int = 21) -> dict:
    """Allowlisted evidence only. The model never receives SQL access or credentials."""
    facts = {}
    for c in CURRENCIES:
        if len(snapshot.rates[c]) > 5:
            facts[f"FX_{c}"] = movement(snapshot, c)
    # Explicitly named currencies need their own historical windows, even when
    # the selected UI currency differs. The analyst narrows these facts per query.
    for c in CURRENCIES:
        for window in HORIZONS[1:]:
            if len(snapshot.rates[c]) > window:
                facts[f"FX_{c}_{window}"] = movement(snapshot, c, window)
    for sid, item in snapshot.indicators.items():
        spec = SERIES[sid]
        facts[sid] = {"series": sid, "name": spec.name, "date": item.day.isoformat(),
                      "frequency": spec.frequency, "unit": spec.unit, "value": item.value,
                      "period_return_pct": item.return_pct, "period_change_pp": item.change_pp}
    if book is not None:
        facts["BOOK"] = {"basis": basis, "historical_observations": horizon if basis == "Historical rate" else None,
                         "payables_cad": str(book.payables), "receivables_cad": str(book.receivables),
                         "net_cad": str(book.net), "variance_cad": str(book.variance),
                         "scenario_net_cad": str(book.scenario), "scenario_impact_cad": str(book.impact),
                         "contributions_cad": {c: str(v) for c,v in book.contributions().items()},
                         "selected_currency_5_observation_impact_cad": str(historical_impact(snapshot,
                             [r.position for r in book.rows], currency)) if len(snapshot.rates[currency]) > 5 else None,
                           "historical_impact_currency": currency,
                           **{f"impact_5_observations_{c.lower()}_cad": str(historical_impact(snapshot,
                               [r.position for r in book.rows], c)) for c in CURRENCIES if len(snapshot.rates[c]) > 5},
                         "positions": [{"currency": r.position.currency, "direction": r.position.direction,
                                        "amount": str(r.position.amount), "latest_rate": str(r.latest_rate),
                                        "latest_date": r.latest_day.isoformat(), "reference_rate": str(r.reference_rate),
                                        "shock_pct": str(r.shock_pct), "scenario_impact_cad": str(r.impact)}
                                        for r in book.rows]}
    return facts
