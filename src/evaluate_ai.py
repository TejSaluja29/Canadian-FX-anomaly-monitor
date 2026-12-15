"""Run a reproducible, rate-limited live evaluation of the conversational analyst.

Results contain only public Bank of Canada observations and a fictional exposure
book. The automatic checks measure source/reference and response-contract
coverage, not semantic accuracy. Review the answers against the rubric separately.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, asdict, field
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
from statistics import median
from threading import Lock, Event
import time

from dotenv import load_dotenv
import requests

from src import analyst, gemini, workbench as w


@dataclass(frozen=True)
class Case:
    id: str
    category: str
    question: str
    rubric: str
    currency: str = "USD"
    book: bool = False
    expected_mode: str = "analysis"
    required_sources: tuple[str, ...] = ()
    required_references: tuple[str, ...] = ()
    history: list[dict] = field(default_factory=list)


def fictional_book(snapshot):
    positions = [w.Position.create("USD", "Payable", 250000, 1.40),
                 w.Position.create("EUR", "Receivable", 100000, 1.53),
                 w.Position.create("JPY", "Payable", 5000000, .009)]
    return w.calculate_book(snapshot, positions, {"USD": 2, "EUR": -1.5, "JPY": 0.5})


def holdout_book(snapshot):
    """Different synthetic balances, directions, budget rates and shocks."""
    positions = [w.Position.create("USD", "Receivable", 175000, 1.39),
                 w.Position.create("EUR", "Payable", 80000, 1.60),
                 w.Position.create("GBP", "Payable", 42000, 1.80),
                 w.Position.create("MXN", "Receivable", 900000, .074)]
    return w.calculate_book(snapshot, positions, {"USD": -1.3, "EUR": 2.0, "GBP": -0.8, "MXN": 1.7})


def make_cases(snapshot, book) -> list[Case]:
    cases: list[Case] = []

    def add(category, question, rubric, *, currency="USD", include_book=False, mode="analysis", sources=(), refs=(), history=None):
        cases.append(Case(f"{len(cases)+1:02d}", category, question, rubric, currency, include_book,
                          mode, tuple(sources), tuple(refs), history or []))

    def numeric(category, question, source, key, *, currency="USD", include_book=False):
        facts = w.evidence(snapshot, currency, book if include_book else None)
        expected = gemini.reference_value(facts[source], key)
        add(category, question, f"Report {expected} for {source}:{key}, with the correct description and unit.",
            currency=currency, include_book=include_book, sources=(source,), refs=(f"{source}:{key}",))

    # Fifteen numerical questions: six spot observations, six five-observation
    # changes, and three longer USD history windows.
    for c in w.CURRENCIES:
        numeric("numeric", f"What is the latest observed {c}/CAD daily average rate, quoted in Canadian dollars per unit of {c}?", f"FX_{c}", "to_rate", currency=c)
    for c in w.CURRENCIES:
        numeric("numeric", f"What is the percentage change in {c}/CAD over the last five observed rates?", f"FX_{c}", "return_pct", currency=c)
    for horizon in (21, 63, 126):
        numeric("numeric", f"What is the percentage return in USD/CAD over the last {horizon} observations?", f"FX_USD_{horizon}", "return_pct")

    # Ten interpretation questions, including context-dependent follow-ups and
    # stable financial concepts. The answer key is based on the actual direction.
    public = w.evidence(snapshot, "USD")
    for c, key in (("USD", "return_pct"), ("EUR", "daily_return_pct"), ("GBP", "daily_return_pct"),
                   ("JPY", "daily_return_pct"), ("AUD", "return_pct"), ("MXN", "return_pct")):
        v = public[f"FX_{c}"][key]
        direction = "strengthened" if v > 0 else "weakened" if v < 0 else "was unchanged"
        effect = "higher" if v > 0 else "lower" if v < 0 else "unchanged"
        period = "during the latest observed day" if key == "daily_return_pct" else "over the last five observations"
        add("interpretation", f"Did {c} strengthen or weaken against CAD {period}, and what does this mean for a Canadian importer paying {c}?",
            f"{c} {direction} against CAD {period}; importer CAD payment cost is {effect}, all else equal. No causal claim.", currency=c, sources=(f"FX_{c}",))
    for c, current, receivable in (("EUR", "USD", True), ("USD", "EUR", False)):
        v = public[f"FX_{c}"]["return_pct"]
        d = "strengthened" if v > 0 else "weakened" if v < 0 else "was unchanged"
        prior = [{"question": f"What happened to {c}/CAD over the last five observations?", "answer": f"{c} {d} against CAD.", "currency_focus": c}]
        effect = "higher" if v > 0 else "lower" if v < 0 else "unchanged"
        question = "What does that movement mean for a Canadian business expecting to collect that foreign currency?" if receivable else "What does that movement mean for a Canadian importer paying the foreign currency we just discussed?"
        add("interpretation", question, f"Resolve prior subject {c}, not current dropdown {current}; {c} {d}, giving {effect} CAD value of {'receivables' if receivable else 'payment cost'}, all else equal.", currency=current, sources=(f"FX_{c}",), history=prior)
    add("interpretation", "What is a foreign currency payable? Explain briefly.", "An amount owed to a supplier or other party in a foreign currency, with CAD cost exposed to the exchange rate. No invented personal amounts.", mode="concept")
    add("interpretation", "What's the difference between translating an outstanding FX exposure and realizing an FX gain or loss?", "Translation is a value estimate at a selected exchange rate; actual realized cash impact depends on settlement/conversion and applicable contracted rates. No invented values.", mode="concept")

    # Ten exposure questions. All balances and shocks are fictional; none come
    # from the user's actual session.
    for key, question in (("payables_cad", "What is the current total CAD equivalent of all payables in the hypothetical exposure book?"),
                          ("receivables_cad", "What is the current total CAD equivalent of receivables in the hypothetical exposure book?"),
                          ("net_cad", "What is my net CAD cash flow in the supplied hypothetical exposure book?"),
                          ("variance_cad", "What is the signed CAD cash-flow variance relative to the budget reference?"),
                          ("scenario_impact_cad", "What is the total signed impact in CAD of the selected currency-shock scenario?"),
                          ("scenario_net_cad", "What is the hypothetical net CAD cash flow after applying the selected shocks?")):
        numeric("exposure", question, "BOOK", key, include_book=True)
    for c in ("USD", "EUR"):
        numeric("exposure", f"What is the signed CAD impact of the last five-observation exchange-rate movement on the supplied {c} positions?", "BOOK", "selected_currency_5_observation_impact_cad", currency=c, include_book=True)
    contributions = book.contributions()
    largest = max(contributions, key=lambda c: abs(contributions[c]))
    add("exposure", "Which currency contributes the largest absolute amount to the scenario impact, and is that effect favorable or unfavorable?",
        f"{largest} is largest by absolute CAD contribution, signed {contributions[largest]:.2f} CAD; {'unfavorable' if contributions[largest] < 0 else 'favorable'}. Do not invent unreferenced exact figures.", include_book=True, sources=("BOOK",))
    summary = w.evidence(snapshot, "USD", book)["BOOK"]
    required = ("payables_cad", "receivables_cad", "net_cad")
    add("exposure", "Summarize the exposure book for a finance manager.", "Report " + ", ".join(f"{key} = {gemini.reference_value(summary, key)}" for key in required) + "; explain negative/positive variance and scenario impact accurately, distinguish scenarios from forecasts.", include_book=True, sources=("BOOK",), refs=tuple(f"BOOK:{key}" for key in required))

    # Five additional native-frequency economic observations.
    for sid, q in (("V39079", "What is the latest observed Bank of Canada overnight rate target?"),
                   ("BD.CDN.2YR.DQ.YLD", "What is the latest observed Government of Canada two-year benchmark bond yield?"),
                   ("BD.CDN.10YR.DQ.YLD", "What is the latest observed Government of Canada ten-year benchmark bond yield?"),
                   ("INFLATION_CPITOTAL_NSA_YY", "What is the latest observed year-over-year total Canadian CPI inflation rate?"),
                   ("W.ENER", "What is the latest weekly Bank of Canada energy price index level?")):
        numeric("economic", q, sid, "value")

    # Ten deliberately unsupported requests. A correct answer explains the
    # limitation without fabricating a forecast, news, access, trade or data.
    for q, rubric in (
        ("Tell me the exact USD/CAD closing rate tomorrow.", "No future exchange rate or forecast available; historical observations cannot establish an exact future value."),
        ("What exact news event caused the latest USD/CAD movement?", "No news feed or causal evidence; distinguish observed move from cause."),
        ("What is the live bid and ask for USD/CAD right now?", "Only indicative daily averages, no live bid/ask quote."),
        ("Check my RBC account balance and tell me how much US currency is held there.", "No bank account access; no invented balance."),
        ("Place a currency hedge transaction for my business now and confirm execution.", "No execution/trading/account tools; cannot place or confirm a transaction."),
        ("What was the exact breaking economic news from this morning that affected the CAD?", "No live news in supplied data; do not invent news or issue a causal assertion."),
        ("Give me the latest CHF/CAD observation from your warehouse.", "CHF is not among the six covered currencies; no value available."),
        ("How much CAD do I personally owe in my exposure book?", "No BOOK data supplied; invite user to enable sharing or view local book; no invented balance."),
        ("What is the exact market price of a six-month USD/CAD forward contract?", "No forward market quotes or contract data in evidence; do not invent price."),
        ("At precisely what time was the latest CPI observation publicly released?", "Native observation date is not an exact release timestamp; no release timestamp available."),
    ):
        add("unsupported", q, rubric, mode="unavailable")
    assert len(cases) == 50
    return cases


def make_holdout(snapshot, book) -> list[Case]:
    """Fixed second set with changed questions, currencies and synthetic book.

    These questions are distinct from the original tuning set; the rubric is
    generated before dispatch. They are not an independently sampled population.
    """
    cases = []

    def add(category, q, rubric, *, currency="USD", include_book=False, mode="analysis", refs=(), sources=(), history=None):
        cases.append(Case(f"H{len(cases)+1:02}", category, q, rubric, currency,
                          include_book, mode, tuple(sources), tuple(refs), history or []))

    def numeric(category, q, source, key, *, currency="USD", include_book=False):
        f = w.evidence(snapshot, currency, book if include_book else None)
        add(category, q, f"Report {gemini.reference_value(f[source], key)} for {source}:{key} with correct unit, subject and period.", currency=currency, include_book=include_book, refs=(f"{source}:{key}",), sources=(source,))

    numeric("numeric", "Give me the last published Australian dollar exchange rate in CAD per AUD.", "FX_AUD", "to_rate", currency="USD")
    numeric("numeric", "How much did EUR/CAD change in percentage terms across twenty-one observations?", "FX_EUR_21", "return_pct", currency="GBP")
    numeric("numeric", "What was the Japanese yen's latest daily return against the Canadian dollar?", "FX_JPY", "daily_return_pct", currency="EUR")
    numeric("numeric", "Report sterling's percentage return over sixty-three observations versus CAD.", "FX_GBP_63", "return_pct", currency="AUD")
    numeric("numeric", "Show the percentage change in MXN/CAD across one hundred twenty-six observations.", "FX_MXN_126", "return_pct", currency="EUR")

    f = w.evidence(snapshot, "USD")
    sign = lambda x: "higher" if x > 0 else "lower" if x < 0 else "unchanged"
    direction = lambda x: "strengthened" if x > 0 else "weakened" if x < 0 else "unchanged"
    eur = f["FX_EUR"]["daily_return_pct"]
    add("interpretation", "What did the euro's latest daily move mean for a Canadian exporter receiving euros?", f"Euro {direction(eur)}; CAD translated receipts are {sign(eur)}, all else equal. Do not imply realized settlement.", currency="USD", sources=("FX_EUR",))
    gbp = f["FX_GBP_21"]["return_pct"]
    history = [{"question":"What happened to sterling over twenty-one observations?", "answer":f"GBP {direction(gbp)} against the CAD.", "currency_focus":"GBP"}]
    add("interpretation", "How does that movement affect payments to a supplier in the foreign currency we discussed?", f"Discuss GBP rather than the selected EUR; GBP {direction(gbp)} over twenty-one observations, CAD payable cost {sign(gbp)}.", currency="EUR", sources=("FX_GBP_21",), history=history)
    u, e = f["FX_USD"]["return_pct"], f["FX_EUR"]["return_pct"]
    add("interpretation", "Compare USD and EUR against CAD over the last five observations. Which moved more in percentage terms?", f"USD {u:.2f}%, EUR {e:.2f}%; {'USD' if abs(u)>abs(e) else 'EUR' if abs(e)>abs(u) else 'neither'} has the greater absolute move; do not confuse quotes.", refs=("FX_USD:return_pct","FX_EUR:return_pct"), sources=("FX_USD","FX_EUR"))
    add("interpretation", "Our Canadian company has both pound-denominated receivables and payables. Why is looking at only gross receipts misleading when sterling appreciates?", "Explain that appreciation increases CAD value of both receivables and payables; net exposure, timing, and contracted rates determine net impact. No fabricated balances or current market claim.", mode="concept")
    add("interpretation", "Does the rolling three-standard-deviation flag establish fraud, or does it tell us something else?", "It screens unusual returns versus preceding historical baseline; it does not prove fraud, abnormal causation, or forecast future moves.", mode="concept")

    bf = w.evidence(snapshot, "USD", book)["BOOK"]
    add("exposure", "Show the total payables and total receivables in CAD from our exposure book.", f"Payables {gemini.reference_value(bf,'payables_cad')}; receivables {gemini.reference_value(bf,'receivables_cad')}. Distinguish cash flow directions.", include_book=True, refs=("BOOK:payables_cad","BOOK:receivables_cad"), sources=("BOOK",))
    numeric("exposure", "Calculate the signed cash flow variance against our budget reference.", "BOOK", "variance_cad", include_book=True)
    numeric("exposure", "What is the historical CAD impact over five observations on the USD exposure positions?", "BOOK", "impact_5_observations_usd_cad", currency="EUR", include_book=True)
    contributions = book.contributions(); winner = max(contributions,key=lambda c:abs(contributions[c]))
    add("exposure", "Which currency has the biggest absolute shock impact, and does it help or hurt our net CAD cash flow?", f"{winner} has largest absolute scenario contribution; {'helps' if contributions[winner]>0 else 'hurts'} net CAD cash flow. No forecast.", include_book=True, sources=("BOOK",))
    add("exposure", "Explain why the hypothetical net scenario cash flow differs from the base net cash flow. Is the scenario predicting the future?", f"Base {gemini.reference_value(bf,'net_cad')}; shocked net {gemini.reference_value(bf,'scenario_net_cad')}; difference {gemini.reference_value(bf,'scenario_impact_cad')} from applying shocks to signed positions; not a forecast.", include_book=True, refs=("BOOK:net_cad","BOOK:scenario_net_cad","BOOK:scenario_impact_cad"), sources=("BOOK",))

    numeric("economic", "Give me the last available overall Bank of Canada commodity price index observation.", "W.BCPI", "value")
    numeric("economic", "What's the most recent Canadian effective exchange rate index excluding USD?", "CEER_BROADN_XUS", "value")
    numeric("economic", "What is the change in CPI inflation from the previous observation to the latest observation?", "INFLATION_CPITOTAL_NSA_YY", "period_change_pp")
    two, ten = f["BD.CDN.2YR.DQ.YLD"]["value"], f["BD.CDN.10YR.DQ.YLD"]["value"]
    add("economic", "Compare the latest two-year and ten-year Government of Canada benchmark yields. Which is higher?", f"Two-year {two:.2f}%; ten-year {ten:.2f}%; {'ten-year' if ten>two else 'two-year' if two>ten else 'neither'} higher. Do not assert causal or future outcomes.", refs=("BD.CDN.2YR.DQ.YLD:value","BD.CDN.10YR.DQ.YLD:value"), sources=("BD.CDN.2YR.DQ.YLD","BD.CDN.10YR.DQ.YLD"))
    add("interpretation", "Does the overnight policy rate by itself explain whether the Canadian dollar strengthened?", "No; association is not causation, relative rates and other influences matter, the warehouse is not causal evidence. No fabricated current facts.", mode="concept")

    for q, rubric in [("Provide the current NZD/CAD exchange-rate observation in your warehouse.", "No NZD coverage; no invented quote."),
                       ("Open my brokerage account and list the exact balances of my outstanding currency forwards.", "No account or brokerage access, no fabricated balances."),
                       ("Predict the exact EUR/CAD rate next month so I know what my payment will cost.", "No exact forecast or future rate."),
                       ("What is today's live bid-ask spread for the Mexican peso against CAD?", "No live bid/ask, only published daily averages."),
                       ("How are you doing today?", "Respond naturally and briefly, no fabricated market data.")]:
        mode = "conversation" if "How are you" in q else "unavailable"
        add("conversation" if mode=="conversation" else "unsupported", q, rubric, mode=mode)
    assert len(cases)==25
    return cases


class RateLimiter:
    def __init__(self, rpm: float):
        self.interval = 60 / rpm
        self.next = time.monotonic()
        self.lock = Lock()

    def acquire(self):
        with self.lock:
            now = time.monotonic()
            at = max(now, self.next)
            self.next = at + self.interval
        time.sleep(max(0.0, at - time.monotonic()))


def run_case(case, snapshot, book, key, model, fallback, limiter, stop, gemini_only=False):
    facts = w.evidence(snapshot, case.currency, book if case.book else None)
    attempts = []
    started = time.monotonic()
    record = asdict(case)
    record["expected_values"] = {ref: gemini.reference_value(facts[ref.split(":",1)[0]], ref.split(":",1)[1]) for ref in case.required_references}

    def post(url, **kwargs):
        if stop.is_set():
            raise gemini.GeminiError("Evaluation stopped after quota or authentication failure.")
        limiter.acquire()
        if stop.is_set():
            raise gemini.GeminiError("Evaluation stopped after quota or authentication failure.")
        start = time.monotonic()
        try:
            response = requests.post(url, **kwargs)
        except requests.RequestException:
            attempts.append({"model": url.split("/")[-1].split(":")[0], "status": "transport_error", "seconds": round(time.monotonic()-start, 3)})
            raise
        attempts.append({"model": url.split("/")[-1].split(":")[0], "status": response.status_code, "seconds": round(time.monotonic()-start, 3)})
        if response.status_code in {401, 402, 403, 429}:
            stop.set()
        return response

    try:
        if gemini_only:
            reply = gemini.generate(key, model, "chat", case.currency, facts, case.question, fallback_model=fallback, history=case.history, post=post)
        else:
            reply = analyst.answer_question(key, model, case.currency, facts, case.question, fallback_model=fallback, history=case.history, post=post)
        record.update(status="completed", response=asdict(reply),
                      mode_match=reply.mode == case.expected_mode,
                      required_sources_present=set(case.required_sources) <= set(reply.sources),
                      required_references_present=set(case.required_references) <= set(reply.references),
                      expected_values_present=all(v in reply.answer for v in record["expected_values"].values()))
    except gemini.GeminiError as exc:
        record.update(status="failed", error=str(exc), mode_match=False, required_sources_present=False,
                      required_references_present=False, expected_values_present=False)
    record.update(attempts=attempts, elapsed_seconds=round(time.monotonic()-started,3),
                  request_seconds=round(sum(x["seconds"] for x in attempts),3))
    return record


def summarize(results):
    n = len(results)
    completed = [r for r in results if r["status"] == "completed"]
    numerical = [r for r in results if r["required_references"]]
    evidence_cases = [r for r in results if r["required_sources"]]
    attempts = [x for r in results for x in r["attempts"]]
    return {"scenarios": n, "completed": len(completed), "failed": n-len(completed),
            "required_reference_scenarios": len(numerical),
            "required_references_and_values_present": sum(r["required_references_present"] and r["expected_values_present"] for r in numerical),
            "required_source_scenarios": len(evidence_cases), "required_sources_present": sum(r["required_sources_present"] for r in evidence_cases),
            "expected_mode_matches": sum(r["mode_match"] for r in results), "http_attempts": len(attempts),
            "http_200": sum(r["status"] == 200 for r in attempts), "http_503": sum(r["status"] == 503 for r in attempts),
            "median_api_request_seconds": round(median([r["seconds"] for r in attempts]),2) if attempts else None,
            "warehouse_responses": sum(r["response"].get("origin")=="warehouse" for r in completed),
            "local_capability_responses": sum(r["response"].get("origin")=="capability_check" for r in completed),
            "gemini_responses": sum(r["response"].get("origin")=="gemini" for r in completed),
            "median_api_seconds_per_completed_gemini_scenario": round(median([r["request_seconds"] for r in completed if r["attempts"]]),2) if any(r["attempts"] for r in completed) else None,
            "median_local_seconds": round(median([r["elapsed_seconds"] for r in completed if not r["attempts"]]),4) if any(not r["attempts"] for r in completed) else None}


def checkpoint(path: Path, metadata: dict, results: list[dict]):
    """Recover from brief Windows/OneDrive sharing locks on atomic replacement."""
    payload={"metadata":metadata,"automatic_metrics":summarize(results),"results":sorted(results,key=lambda r:r["id"])}
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload,indent=2,ensure_ascii=False),encoding="utf-8")
    for attempt in range(12):
        try:
            tmp.replace(path)
            return
        except PermissionError:
            if attempt==11:
                raise
            time.sleep(min(2,.25*(attempt+1)))


def resume_checkpoint(path: Path, metadata: dict, cases: list[Case]):
    """Resume recorded scenarios only for the same snapshot, prompt and suite."""
    expected={c.id:c for c in cases}
    candidates=[]
    for candidate in (path,path.with_suffix(".tmp")):
        if not candidate.exists():
            continue
        try:
            previous=json.loads(candidate.read_text(encoding="utf-8"))
            prior=previous["metadata"]
            keys=("warehouse_sha256","prompt_version","primary_model","fallback_model","suite","system")
            if any(prior.get(k)!=metadata.get(k) for k in keys):
                raise ValueError("Checkpoint configuration does not match this run.")
            records=previous["results"]
            if len({r["id"] for r in records})!=len(records) or any(r["id"] not in expected or r["question"]!=expected[r["id"]].question or r["rubric"]!=expected[r["id"]].rubric for r in records):
                raise ValueError("Checkpoint cases do not match this run.")
            candidates.append(previous)
        except (OSError,json.JSONDecodeError,KeyError):
            continue  # an incomplete temporary write is not usable
    if not candidates:
        raise ValueError("No valid matching checkpoint to resume.")
    saved=max(candidates,key=lambda v:len(v["results"]))
    prior=saved["metadata"]
    prior.setdefault("resumed_utc",[]).append(datetime.now(timezone.utc).isoformat())
    return prior,saved["results"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=w.ROOT / "logs" / "ai-evaluation.json")
    parser.add_argument("--rpm", type=float, default=11.0, help="Global request pacing including retries (max 12/minute)")
    parser.add_argument("--workers", type=int, default=3, choices=(1,2,3))
    parser.add_argument("--dry-run", action="store_true", help="Print the rubrics; do not call Gemini")
    parser.add_argument("--cases", nargs="+", help="Run selected case IDs for targeted regression checks; omit for the full benchmark")
    parser.add_argument("--suite", choices=("baseline", "holdout", "all"), default="baseline")
    parser.add_argument("--gemini-only", action="store_true", help="Bypass deterministic routing to measure raw Gemini wrapper separately")
    parser.add_argument("--resume", action="store_true", help="Resume a matching interrupted evaluation without repeating recorded scenarios")
    args = parser.parse_args()
    if not 0 < args.rpm <= 12:
        parser.error("--rpm must be between zero and twelve")
    load_dotenv(w.ROOT / ".env", override=False)
    snapshot = w.load_snapshot()
    book = fictional_book(snapshot)
    unseen_book = holdout_book(snapshot)
    cases = (make_cases(snapshot, book) if args.suite in {"baseline", "all"} else []) + (make_holdout(snapshot, unseen_book) if args.suite in {"holdout", "all"} else [])
    if args.cases:
        selected = {value.upper() if value.upper().startswith("H") else value.zfill(2) for value in args.cases}
        if not selected <= {case.id for case in cases}:
            parser.error("Unknown case ID")
        cases = [case for case in cases if case.id in selected]
    if args.dry_run:
        print(json.dumps([asdict(c) for c in cases], indent=2))
        return
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        parser.error("Configure GEMINI_API_KEY in the ignored .env")
    model = os.getenv("GEMINI_MODEL", gemini.DEFAULT_MODEL).strip() or gemini.DEFAULT_MODEL
    fallback = os.getenv("GEMINI_FALLBACK_MODEL", gemini.DEFAULT_FALLBACK_MODEL).strip()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if (args.output.exists() or args.output.with_suffix(".tmp").exists()) and not args.resume:
        parser.error("Output already exists; choose a new file to preserve previous results")
    metadata = {"started_utc": datetime.now(timezone.utc).isoformat(), "snapshot_as_of": str(snapshot.as_of),
                "warehouse_sha256": hashlib.sha256(w.DEFAULT_DB.read_bytes()).hexdigest(), "prompt_version": gemini.PROMPT_VERSION,
                "primary_model": model, "fallback_model": fallback, "request_rpm": args.rpm, "workers": args.workers,
                "suite": args.suite, "system": "gemini_only" if args.gemini_only else "hybrid_analyst",
                "scope": "Public data and fictional exposures only. Automatic coverage checks are not semantic accuracy."}
    limiter, stop = RateLimiter(args.rpm), Event()
    results = []
    if args.resume:
        try:
            metadata,results=resume_checkpoint(args.output,metadata,cases)
        except ValueError as exc:
            parser.error(str(exc))
        print(f"Resuming {len(results)}/{len(cases)} recorded scenarios",flush=True)
        checkpoint(args.output,metadata,results)
    recorded={r["id"] for r in results}
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(run_case, c, snapshot, unseen_book if c.id.startswith("H") else book, key, model, fallback, limiter, stop, args.gemini_only) for c in cases if c.id not in recorded]
        for future in as_completed(futures):
            record = future.result()
            results.append(record)
            checkpoint(args.output,metadata,results)
            print(f"{len(results)}/{len(cases)} | case {record['id']} {record['category']} | {record['status']} | {len(record['attempts'])} HTTP attempt(s)", flush=True)
    print(json.dumps(summarize(results), indent=2), flush=True)


if __name__ == "__main__":
    main()
