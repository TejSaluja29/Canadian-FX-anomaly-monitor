"""Hybrid research service: deterministic facts, bounded Gemini interpretation.

Only high-confidence data lookups and simple directional translations are
answered locally. Ambiguous questions and multi-factor interpretation use the
existing validated Gemini boundary; no model-generated SQL or arithmetic.
"""
from __future__ import annotations

import re
from decimal import Decimal

from src import gemini


CURRENCIES = {
    "USD": r"USD|US dollars?|U\.S\. dollars?|United States dollars?|American dollars?",
    "EUR": r"EUR|euros?", "GBP": r"GBP|British pounds?|pounds? sterling|sterling",
    "JPY": r"JPY|Japanese yen|yen", "AUD": r"AUD|Australian dollars?",
    "MXN": r"MXN|Mexican pesos?",
}
INDICATORS = {
    "V39079": r"overnight (?:rate|target)|policy (?:interest )?rate|overnight interest rate|target for the overnight rate",
    "BD.CDN.2YR.DQ.YLD": r"(?:two|2)[ -]?(?:year|yr).{0,45}\b(?:yield|bond|benchmark)\b|\b(?:yield|bond).{0,25}(?:two|2)[ -]?(?:year|yr)",
    "BD.CDN.10YR.DQ.YLD": r"(?:ten|10)[ -]?(?:year|yr).{0,45}\b(?:yield|bond|benchmark)\b|\b(?:yield|bond).{0,25}(?:ten|10)[ -]?(?:year|yr)",
    "INFLATION_CPITOTAL_NSA_YY": r"\bCPI\b|consumer price inflation|headline inflation|inflation rate",
    "W.ENER": r"\benergy (?:price |commodity )?index\b",
    "W.BCPI": r"\b(?:bank of canada )?(?:overall |total )?commodity (?:price )?index\b",
    "CEER_BROADN_XUS": r"(?:effective exchange rate|CEER).*?(?:exclud|without).{0,15}(?:US|U\.S\.|USD)",
    "CEER_BROADN": r"effective exchange rate|\bCEER\b",
}
WINDOWS = {5: r"5|five", 21: r"21|twenty[ -]one", 63: r"63|sixty[ -]three", 126: r"126|one hundred (?:and )?twenty[ -]six"}


def currencies(text: str) -> set[str]:
    return {c for c, pattern in CURRENCIES.items() if re.search(rf"\b(?:{pattern})\b", text, re.I)}


def indicators(text: str) -> set[str]:
    ids = {sid for sid, pattern in INDICATORS.items() if re.search(pattern, text, re.I) or sid.lower() in text.lower()}
    if "CEER_BROADN_XUS" in ids:
        ids.discard("CEER_BROADN")
    return ids


def window(text: str) -> int | None:
    """Return one supported observation lag, or daily=1. Never infer calendar days."""
    matches = {n for n, p in WINDOWS.items() if re.search(rf"\b(?:{p})[ -]+(?:observations?|observed (?:rates?|days?)|(?:trading|business) sessions?|sessions?|observed closes?)\b", text, re.I)}
    if re.search(r"\b(?:latest observed day|most recent observed day|latest daily (?:return|change)|daily (?:return|move|change)|one[ -]observation|single observed day|most recent session)\b", text, re.I):
        matches.add(1)
    return next(iter(matches)) if len(matches) == 1 else None


def _ref(source: str, field: str) -> str:
    return f"[[{source}:{field}]]"


def _reply(answer: str, facts: dict, sources: tuple[str, ...], *, mode: str = "analysis", origin: str = "warehouse") -> gemini.ChatReply:
    """Reuse the same reference renderer and evidence contract as Gemini."""
    reply = gemini.validate_chat_answer({"answer": answer, "mode": mode, "sources": list(sources)}, facts)
    return gemini.replace(reply, origin=origin)


def _unavailable(text: str) -> gemini.ChatReply:
    return _reply(text, {}, (), mode="unavailable", origin="capability_check")


def _numeric_sign(value) -> int:
    v = Decimal(str(value))
    return (v > 0) - (v < 0)


def _direction(sign: int, positive: str, negative: str, zero: str) -> str:
    return positive if sign > 0 else negative if sign < 0 else zero


def _atomic_request(q: str) -> bool:
    # Leave explanations, comparisons, multiple periods, and causal questions to
    # the interpretation model rather than silently answer only one part.
    return not re.search(r"\b(?:why|cause[ds]?|predict|forecast|compare|versus|vs\.?|correlat\w*|relationship|drivers?|recommend|strategy|hedge|trade|portfolio allocation)\b", q, re.I)


def _book_answer(q: str, currency: str, facts: dict) -> gemini.ChatReply | None:
    if "BOOK" not in facts:
        return None
    book = facts["BOOK"]
    r = lambda key: _ref("BOOK", key)
    book_words = bool(re.search(r"\b(?:exposure book|cash[ -]?flow|positions?|scenario|payables|receivables|budget reference|budget variance|net exposure)\b", q, re.I))
    if not book_words:
        return None
    # Explaining the difference between the already-calculated base and shock
    # values is deterministic, even when phrased as a why/forecast question.
    if (re.search(r"\b(?:scenario|shock|shocks|shocked)\b", q, re.I)
            and re.search(r"\b(?:base|baseline|unshocked|current)\b", q, re.I)
            and re.search(r"\b(?:net|cash[ -]?flow)\b", q, re.I)
            and re.search(r"\b(?:differ\w*|impact|change|why|compare|effect)\b", q, re.I)
            and all(book.get(k) is not None for k in ("net_cad", "scenario_net_cad", "scenario_impact_cad"))):
        effect = _direction(_numeric_sign(book["scenario_impact_cad"]), "improves", "reduces", "does not change")
        return _reply(f"Base net CAD cash flow is {r('net_cad')}; the shocked net is {r('scenario_net_cad')}. The difference of {r('scenario_impact_cad')} {effect} net cash flow because the selected exchange-rate shocks are applied to the signed payables and receivables, holding foreign-currency amounts fixed. This measures sensitivity under a hypothetical set of shocks, not a forecast, and settlement may occur at different or contracted rates.", facts, ("BOOK",))
    if not _atomic_request(q):
        return None
    if re.search(r"\b(?:summari[sz]e|summary|overview|snapshot|brief)\b", q, re.I) and re.search(r"\b(?:book|exposure|positions|cash[ -]?flow)\b", q, re.I):
        variance = _direction(_numeric_sign(book["variance_cad"]), "improves", "reduces", "does not change")
        impact = _direction(_numeric_sign(book["scenario_impact_cad"]), "improves", "reduces", "does not change")
        return _reply(f"The exposure book has payables of {r('payables_cad')} and receivables of {r('receivables_cad')}. Net CAD cash flow is {r('net_cad')}. The variance of {r('variance_cad')} {variance} net cash flow against the selected reference. The hypothetical currency shocks produce an impact of {r('scenario_impact_cad')}, which {impact} net cash flow, leaving a scenario net of {r('scenario_net_cad')}. These are translated cash-flow estimates and sensitivity scenarios, not forecasts or realized gains and losses.", facts, ("BOOK",))
    if re.search(r"\b(?:largest|greatest|biggest|most)\b", q, re.I) and re.search(r"\b(?:contribut\w*|impact|effect)\b", q, re.I) and re.search(r"\b(?:scenario|shock)\b", q, re.I):
        values = {c: Decimal(v) for c, v in book.get("contributions_cad", {}).items()}
        largest = max((abs(v) for v in values.values()), default=Decimal(0))
        if not largest:
            return _reply("No currency contributes a nonzero scenario impact.", facts, ("BOOK",))
        winners = [f"{c} ({'favorable' if v > 0 else 'unfavorable'} impact on net CAD cash flow)" for c, v in values.items() if abs(v) == largest]
        return _reply("Largest absolute scenario contribution: " + ", ".join(winners) + ". This is a hypothetical sensitivity, not a forecast.", facts, ("BOOK",))
    # Require a financial amount request; a definition is not an exposure query.
    if not re.search(r"\b(?:how much|what is|what are|calculate|give|show|report|amount|value|total|quantify|tell me|find)\b", q, re.I):
        return None
    targets = []
    if re.search(r"\b(?:payables|receivables)\b", q, re.I) and not (re.search(r"\b(?:total|all|CAD|amount|value|equivalent|book|owed|owe|due)\b", q, re.I)):
        return None
    if re.search(r"\b(?:impact|effect|change)\b", q, re.I) and window(q) == 5 and re.search(r"\b(?:positions?|historical|exposure)\b", q, re.I):
        chosen = currencies(q)
        if len(chosen) != 1:
            return None
        c = next(iter(chosen))
        key = "selected_currency_5_observation_impact_cad" if book.get("historical_impact_currency", currency) == c else f"impact_5_observations_{c.lower()}_cad"
        if book.get(key) is None:
            return None
        sign = _numeric_sign(book[key])
        effect = _direction(sign, "increased", "reduced", "did not change")
        return _reply(f"The historical five-observation exchange-rate movement on the supplied {c} positions has a signed CAD impact of {r(key)}. This {effect} translated net CAD cash flow, not necessarily realized settlement value.", facts, ("BOOK",))
    if re.search(r"\bvariance\b|\b(?:difference|change)\b.{0,40}\bbudget\b", q, re.I):
        targets.append(("variance_cad", "Signed change relative to the selected reference"))
    elif re.search(r"\b(?:scenario|shock|shocks|shocked)\b", q, re.I):
        if re.search(r"\bnet\b", q, re.I) and not re.search(r"\b(?:impact|change|difference)\b", q, re.I):
            targets.append(("scenario_net_cad", "Hypothetical net CAD cash flow after the selected shocks"))
        elif re.search(r"\b(?:impact|change|difference)\b", q, re.I):
            targets.append(("scenario_impact_cad", "Signed scenario impact on net CAD cash flow"))
    else:
        # A currency-specific request is not the whole-book total.
        if currencies(q):
            return None
        if re.search(r"\bpayables\b|\b(?:total|all)\b.{0,25}\bowed\b", q, re.I):
            targets.append(("payables_cad", "Total CAD equivalent of payables"))
        if re.search(r"\breceivables\b", q, re.I):
            targets.append(("receivables_cad", "Total CAD equivalent of receivables"))
        if re.search(r"\bnet\b", q, re.I):
            targets.append(("net_cad", "Net CAD cash flow"))
    if not targets or any(book.get(key) is None for key, _ in targets):
        return None
    answer = ". ".join(f"{label}: {r(key)}" for key, label in targets) + "."
    for key, _ in targets:
        if key in {"variance_cad", "scenario_impact_cad"}:
            effect = _direction(_numeric_sign(book[key]), "improves", "reduces", "does not change")
            answer += f" This {effect} net CAD cash flow."
    return _reply(answer + " These are translated amounts, not actual settled cash flows or forecasts.", facts, ("BOOK",))


def _fx_answer(q: str, selected: str, facts: dict, history: list[dict]) -> gemini.ChatReply | None:
    if not _atomic_request(q) or indicators(q) or re.search(r"\b(?:book|positions?|account|scenario|shock|balance|amount owed|economic indicators?|interest rate|policy rate)\b", q, re.I):
        return None
    chosen = currencies(q)
    previous = gemini.followup_currency(q, history, facts)
    if len(chosen) > 1 or (not chosen and not previous):
        return None
    c = next(iter(chosen)) if chosen else previous
    # Inverse and cross rates are not the CAD-per-foreign-unit fact.
    if re.search(rf"\bCAD\s*/\s*{c}\b|\bforeign (?:currency )?units? per (?:Canadian dollar|CAD)\b", q, re.I):
        return None
    horizon = window(q)
    if horizon is None and previous and not chosen:
        for turn in reversed(history[-6:]):
            if c in currencies(str(turn.get("question", ""))):
                horizon = window(str(turn.get("question", "")))
                break
    is_payable = bool(re.search(r"\b(?:importers?|payables?|paying|payment costs?|pay suppliers?|payments? to (?:a |our |the )?(?:suppliers?|vendors?)|fixed foreign invoice)\b", q, re.I))
    is_receivable = bool(re.search(r"\b(?:exporters?|receivables?|collect|collecting|receive|receiving|foreign revenue)\b", q, re.I))
    movement = bool(re.search(r"\b(?:return|change|movement|move|strengthen\w*|weaken\w*|appreciat\w*|depreciat\w*|rose|fell|gain|loss|up or down)\b", q, re.I))
    if horizon is not None and (movement or is_payable or is_receivable):
        source = f"FX_{c}" if horizon in {1, 5} else f"FX_{c}_{horizon}"
        field = "daily_return_pct" if horizon == 1 else "return_pct"
        fact = facts.get(source, {})
        if fact.get(field) is None:
            return None
        sign = _numeric_sign(fact[field])
        direction = _direction(sign, "strengthened", "weakened", "remained unchanged")
        period = f"on the latest observed day ({_ref(source, 'to_date')})" if horizon == 1 else f"over the {_ref(source, 'observations')}-observation interval from {_ref(source, 'from_date')} to {_ref(source, 'to_date')}"
        text = f"{c} {direction} against CAD {period}. The {c}/CAD percentage change was {_ref(source, field)}."
        if is_payable:
            effect = _direction(sign, "higher", "lower", "unchanged")
            text += f" A Canadian importer or business paying {c} faces {effect} CAD payment costs for the same foreign-currency amount, all else equal."
        if is_receivable:
            effect = _direction(sign, "higher", "lower", "unchanged")
            text += f" A Canadian exporter or business collecting {c} receives a {effect} translated CAD value for the same foreign-currency amount, all else equal."
        return _reply(text, facts, (source,))
    if horizon is None and not movement and not (is_payable or is_receivable) and re.search(r"\b(?:latest|current|most recent|last published|last available)\b", q, re.I) and re.search(r"\b(?:rate|quote|observation|value|exchange)\b", q, re.I):
        source = f"FX_{c}"
        if facts.get(source, {}).get("to_rate") is None:
            return None
        return _reply(f"The latest observed {c}/CAD daily average is {_ref(source, 'to_rate')} CAD per unit of {c}, dated {_ref(source, 'to_date')}. It is an indicative historical daily average, not a live trading quote.", facts, (source,))
    return None


def _indicator_answer(q: str, facts: dict) -> gemini.ChatReply | None:
    ids = indicators(q)
    # A currency in the name of an excluded-US index is not an FX pair lookup.
    index_exclusion = ids == {"CEER_BROADN_XUS"} and currencies(q) <= {"USD"}
    if len(ids) != 1 or not _atomic_request(q) or (currencies(q) and not index_exclusion):
        return None
    sid = next(iter(ids))
    f = facts.get(sid, {})
    if f.get("value") is None or not re.search(r"\b(?:latest|current|most recent|last published|last available)\b", q, re.I):
        return None
    if re.search(r"\b(?:time|timestamp|released at|release date|publish\w* at|what caused|implications|what does|meaning|affect)\b", q, re.I):
        return None
    if re.search(r"\b(?:change|movement|increase|decrease|return)\b", q, re.I):
        key = "period_change_pp" if f.get("unit") == "Percent" else "period_return_pct"
        if f.get(key) is None or re.search(r"\b(?:month|year|week|\d+ days)\b", q, re.I) and not re.search(r"\b(?:latest observation|previous observation|native period)\b", q, re.I):
            return None
        return _reply(f"The latest observation for {f['name']} is {_ref(sid, 'value')}, dated {_ref(sid, 'date')}. Its change from the previous native-frequency observation is {_ref(sid, key)}.", facts, (sid,))
    # Source labels occasionally contain maturity digits. Use words so they are
    # never mistaken for model-generated data figures by the shared renderer.
    name = f["name"].replace("2-year", "two-year").replace("10-year", "ten-year")
    return _reply(f"The latest observed {name} is {_ref(sid, 'value')}, dated {_ref(sid, 'date')} ({f['frequency']} series).", facts, (sid,))


def local_answer(question: str, currency: str, facts: dict, history: list[dict] | None = None) -> gemini.ChatReply | None:
    """Return a grounded direct answer only for recognized, well-defined tasks."""
    q = " ".join(question.lower().split())
    # Explicit unsupported capabilities. Do not refuse conceptual questions or
    # historical comparisons merely because they mention a forecast or a hedge.
    if re.search(r"\b(?:exact|live|real[ -]time|current)\b", q) and re.search(r"\b(?:bid|ask|bid[ -]ask|forward (?:contract|price|rate)|trading quote)\b", q):
        return _unavailable("The warehouse contains published indicative daily averages, not live bid/ask or forward-market prices.")
    if re.search(r"\b(?:tomorrow|next week|next month|future)\b", q) and re.search(r"\b(?:rate|exchange rate|usd/cad|closing|price)\b", q) and re.search(r"\b(?:exact|will|predict|forecast)\b", q):
        return _unavailable("The warehouse contains historical observations only. I have no exact future exchange rate or forecast.")
    pair = re.search(r"\b([a-z]{3})\s*/\s*cad\b", q)
    if pair and pair[1].upper() not in CURRENCIES and re.search(r"\b(?:rate|quote|observation|price)\b", q):
        return _unavailable(f"{pair[1].upper()}/CAD is not covered by the warehouse's currency series.")
    if "BOOK" not in facts and re.search(r"\b(?:my|our|personally)\b", q) and re.search(r"\b(?:exposure book|payables|receivables|cash flow|owe|positions)\b", q) and re.search(r"\b(?:how much|what is|what are|show|tell|calculate)\b", q):
        return _unavailable("No exposure book was supplied. Enable exposure sharing for book-based research or use the local Exposure book workspace to view the calculated amounts.")
    # Do not answer an exact-news/causality request via the numerical lookup.
    if re.search(r"\b(?:news|caused|cause|release timestamp|publicly released|exact time)\b", q):
        return None
    for answer in (_book_answer(q, currency, facts),):
        if answer is not None:
            return answer
    return _indicator_answer(q, facts) or _fx_answer(q, currency, facts, history or [])


def narrow_evidence(question: str, currency: str, facts: dict, history: list[dict]) -> dict:
    """Select relevant, allowlisted facts without interpreting arbitrary SQL."""
    q = question.lower()
    chosen = currencies(q)
    prior = gemini.followup_currency(question, history, facts)
    if not chosen and prior:
        chosen = {prior}
    ids = indicators(q)
    book_requested = bool(re.search(r"\b(?:book|positions|payables|receivables|cash[ -]?flow|scenario|shock|budget|exposure)\b", q) and re.search(r"\b(?:my|our|supplied|selected|hypothetical|book|positions|scenario|budget)\b", q))
    broader = bool(re.search(r"\b(?:market|macro|economic context|all currencies|overall|compare|relationship|factors|indicators|briefing)\b", q))
    if broader or (not chosen and not ids and not book_requested):
        # General chat never needs private exposure amounts without an explicit
        # book-related task, even when the user opted in to sharing.
        return {k: v for k, v in facts.items() if (k != "BOOK" or book_requested) and (not re.fullmatch(r"FX_[A-Z]+_\d+", k) or k.startswith(f"FX_{currency}_"))}
    out = {k: v for k, v in facts.items() if k in ids or any(k == f"FX_{c}" or k.startswith(f"FX_{c}_") for c in chosen)}
    if book_requested and "BOOK" in facts:
        out["BOOK"] = facts["BOOK"]
    return out or {k: v for k, v in facts.items() if k != "BOOK"}


def answer_question(api_key: str, model: str, currency: str, facts: dict, question: str, *, fallback_model: str = "", history: list[dict] | None = None, post=None) -> gemini.ChatReply:
    """Production route, also used by the evaluation harness. No API for exact lookups."""
    if not question.strip() or len(question) > 1500:
        raise gemini.GeminiError("Invalid request.")
    try:
        answer = local_answer(question, currency, facts, history)
    except (gemini.ValidationError, KeyError, ValueError, ArithmeticError):
        answer = None  # an unavailable fact must not be guessed or crash the UI
    if answer is not None:
        return answer
    evidence = narrow_evidence(question, currency, facts, history or [])
    return gemini.generate(api_key, model, "chat", currency, evidence, question,
                           fallback_model=fallback_model, history=history, post=post)
