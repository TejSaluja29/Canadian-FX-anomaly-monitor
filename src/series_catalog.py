"""Bank of Canada Valet series and ingestion contracts."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Series:
    name: str
    unit: str
    category: str
    frequency: str = "Business daily"
    max_age_days: int = 7
    overlap_days: int = 7
    positive: bool = True


def fx(currency: str, name: str) -> Series:
    return Series(f"{currency}/CAD daily average exchange rate", f"Canadian dollars per {name}", "fx")


SERIES = {
    "FXUSDCAD": fx("USD", "US dollar"),
    "FXEURCAD": fx("EUR", "euro"),
    "FXGBPCAD": fx("GBP", "UK pound sterling"),
    "FXJPYCAD": fx("JPY", "Japanese yen"),
    "FXAUDCAD": fx("AUD", "Australian dollar"),
    "FXMXNCAD": fx("MXN", "Mexican peso"),
    "CEER_BROADN": Series("Daily nominal Canadian effective exchange rates", "Index", "currency_strength", "Daily"),
    "CEER_BROADN_XUS": Series("Daily nominal CEER excluding the US dollar", "Index", "currency_strength", "Daily"),
    "V39079": Series("Target for the overnight rate", "Percent", "policy_rate", positive=False),
    "BD.CDN.2YR.DQ.YLD": Series("Government of Canada 2-year benchmark bond yield", "Percent", "bond_yield", positive=False),
    "BD.CDN.10YR.DQ.YLD": Series("Government of Canada 10-year benchmark bond yield", "Percent", "bond_yield", positive=False),
    "W.BCPI": Series("Weekly Bank of Canada commodity price index", "Index", "commodity", "Weekly", 21, 120),
    "W.ENER": Series("Weekly Bank of Canada energy price index", "Index", "commodity", "Weekly", 21, 120),
    "INFLATION_CPITOTAL_NSA_YY": Series("Total CPI inflation (year-over-year)", "Percent", "inflation", "Monthly", 75, 400, False),
}

LEGACY_SERIES = ("FXUSDCAD", "V39079")
