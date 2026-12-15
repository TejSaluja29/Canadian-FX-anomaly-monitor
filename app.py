"""Canada FX Workbench: Streamlit front end for validated warehouse facts."""
from __future__ import annotations

import os
from html import escape
from pathlib import Path
from dataclasses import asdict, is_dataclass

import altair as alt
import duckdb
import pandas as pd
import streamlit as st
from dotenv import load_dotenv

from src import analyst, gemini, workbench as w
from src.series_catalog import SERIES
from src.workbench_sync import sync_warehouse

load_dotenv(w.ROOT / ".env", override=False)
st.set_page_config(page_title="FX Workbench", page_icon="📊", layout="wide")
st.markdown("""<style>
:root{--nav:#102b48;--line:#dce4ed;--ink:#172b45;--muted:#68798d;--blue:#2462ba}
.stApp{background:#edf2f7}
.block-container{max-width:1560px;padding:4.1rem 2.4rem 2.6rem}
.fx-header{background:#102b48;color:#fff;border-radius:8px;padding:.9rem 1.15rem;display:flex;align-items:center;justify-content:space-between;margin-bottom:.65rem}
.fx-brand{font-weight:650;font-size:1.2rem;letter-spacing:-.025em;border-left:4px solid #80b7f0;padding-left:.8rem}
.fx-date{color:#d4e2f0;font-size:.82rem}
div[data-testid="stRadio"]>div[role="radiogroup"]{gap:.35rem;padding:0}
label[data-testid="stRadioOption"]{background:#fff;border:1px solid #cbd7e4;border-radius:5px;padding:.45rem .85rem;min-height:38px;transition:background .12s}
label[data-testid="stRadioOption"]>div>div:first-child:not([data-testid="stMarkdownContainer"]){display:none}
label[data-testid="stRadioOption"][data-selected="true"]{background:#e0ebfa;border-color:#7ba6db;color:#173c6d;font-weight:650}
label[data-testid="stRadioOption"]:hover{background:#e7effa}
label[data-testid="stRadioOption"]:focus-within{outline:2px solid #85b2f4;outline-offset:2px}
label[data-testid="stRadioOption"] p{margin:0!important;font-size:.86rem}
div[data-testid="stHeadingWithActionElements"] h3{border-left:3px solid #477cbd;padding-left:.55rem}
.fx-metrics{display:grid;gap:.65rem;margin:.4rem 0}
.fx-metrics .label{font-size:.79rem;color:#68798d}
.fx-metrics .value{font-size:1.45rem;font-weight:650;letter-spacing:-.025em}
.fx-metrics .line{border-top:1px solid #dce4ed;padding:.62rem 0 0}
div[data-testid="stVerticalBlock"][class*="st-key-panel_"]{background:#fff;border-radius:8px;box-shadow:0 2px 8px #172b4510}
h1{font-size:1.9rem!important;letter-spacing:-.04em}
h2{font-size:1.16rem!important}h3{font-size:1rem!important}
.fx-summary{background:#102b48;color:#fff;padding:1.1rem 1.2rem;border-radius:7px;margin:.25rem 0 .5rem}
.fx-summary .label{color:#bed1e5;font-size:.8rem}.fx-summary .number{font-size:1.95rem;font-weight:650;margin:.35rem 0 .8rem;letter-spacing:-.04em}
.fx-summary .line{display:flex;justify-content:space-between;border-top:1px solid #385673;padding:.4rem 0;color:#e5eef7;font-size:.86rem}
.fx-text{line-height:1.7;color:#344b63;white-space:pre-wrap;font-size:.94rem}
.fx-gain{color:#137a60}.fx-loss{color:#ba3f4c}
.fx-fact{background:#edf4fc;border-radius:5px;color:#1c508c;padding:.8rem 1rem;font-weight:600}
div[data-testid="stDataFrame"]{border-radius:5px}
@media(max-width:700px){.block-container{padding:4.1rem .8rem 1.2rem}.fx-header{flex-wrap:wrap;gap:.5rem}}
</style>""", unsafe_allow_html=True)

PAGES = ("Exposure book", "Market briefing", "AI Analyst")
KEY = os.getenv("GEMINI_API_KEY", "").strip()
MODEL = os.getenv("GEMINI_MODEL", gemini.DEFAULT_MODEL).strip() or gemini.DEFAULT_MODEL
FALLBACK_MODEL = os.getenv("GEMINI_FALLBACK_MODEL", gemini.DEFAULT_FALLBACK_MODEL).strip()


@st.cache_data(ttl=300, show_spinner=False)
def cloud_sync(repo: str, target: str, marker: str, _token: str):
    try:
        return sync_warehouse(repo, _token, Path(target), Path(marker)), True
    except Exception:
        return "GitHub refresh unavailable", False


@st.cache_data(max_entries=8, show_spinner=False)
def warehouse(path: str, modified_ns: int, size: int):
    return w.load_snapshot(Path(path))


db = Path(os.getenv("FX_DUCKDB_PATH", str(w.DEFAULT_DB)))
repo, token = os.getenv("FX_GITHUB_REPOSITORY", "").strip(), os.getenv("FX_GITHUB_TOKEN", "").strip()
sync_status = "Local warehouse"
sync_failed = False
if repo and token:
    target = w.ROOT / "data" / "workbench-cloud.duckdb"
    sync_status, ok = cloud_sync(repo, str(target), str(w.ROOT / "logs" / "workbench-snapshot.json"), token)
    sync_failed = not ok
    if target.exists():
        db = target
try:
    stat = db.stat()
    snapshot = warehouse(str(db.resolve()), stat.st_mtime_ns, stat.st_size)
except (OSError, duckdb.Error, ValueError):
    st.error("The published warehouse is unavailable. Run the pipeline or configure GitHub artifact sync, then refresh.")
    st.stop()

st.markdown(f'<div class="fx-header"><div class="fx-brand">FX Workbench</div><div class="fx-date">Bank of Canada · {snapshot.as_of:%b %d, %Y}</div></div>',
            unsafe_allow_html=True)
nav, refresh = st.columns([5, 1], vertical_alignment="center")
with nav:
    st.radio("Navigation", PAGES, horizontal=True, label_visibility="collapsed", key="page")
with refresh:
    if st.button("Refresh data", width="stretch"):
        cloud_sync.clear()
        warehouse.clear()
        st.rerun()
if sync_failed:
    st.warning("GitHub refresh unavailable. Displaying the last available warehouse.")

def seed():
    return [{"Currency": "USD", "Cash flow": "Payable", "Foreign amount": 250000.0, "Budget rate": 1.40},
            {"Currency": "EUR", "Cash flow": "Receivable", "Foreign amount": 100000.0, "Budget rate": 1.53}]


for k, v in {"inputs": seed(), "editor_base": seed(), "basis": "Budget rate", "horizon": 21,
             "shocks": {c: 2.0 for c in w.CURRENCIES}, "currency": "USD", "ai_share_book": False,
             "brief_cache": {}, "conversation": [], "pending_question": None,
             "input_error": None}.items():
    if k not in st.session_state:
        st.session_state[k] = v

# Preserve widget-backed analytical selections when navigating to another page.
for k in ("basis", "horizon", "currency"):
    st.session_state[k] = st.session_state[k]


def positions_from(rows):
    positions = []
    for row in rows:
        fields = [row.get(k) for k in ("Currency", "Cash flow", "Foreign amount", "Budget rate")]
        if all(pd.isna(v) for v in fields):
            continue
        if any(pd.isna(v) for v in fields):
            raise ValueError("Complete all four fields for each position.")
        positions.append(w.Position.create(*fields))
    return positions


def current_book():
    return w.calculate_book(snapshot, positions_from(st.session_state.inputs),
                            st.session_state.shocks, st.session_state.basis, st.session_state.horizon)


def go(page, question=None):
    st.session_state.page = page
    st.session_state.pending_question = question


def cad(v, signed=False):
    return f"{'+' if signed and v > 0 else ''}{'-' if v < 0 else ''}C${abs(v):,.0f}"


def rate(currency, v):
    return f"{v:.5f}" if currency in {"JPY", "MXN"} else f"{v:.4f}"


def pct(v):
    return "—" if v is None else f"{v:+.2f}%"


def plain(text):
    st.markdown(f'<div class="fx-text">{escape(text)}</div>', unsafe_allow_html=True)


def editable_positions():
    if "positions_editor" not in st.session_state:
        st.session_state.editor_base = st.session_state.inputs
    cols = ["Currency", "Cash flow", "Foreign amount", "Budget rate"]
    data = pd.DataFrame(st.session_state.editor_base, columns=cols)
    return st.data_editor(data, key="positions_editor", hide_index=True, num_rows="dynamic",
                          width="stretch",
                          column_config={
                              "Currency": st.column_config.SelectboxColumn(options=list(w.CURRENCIES), required=True),
                              "Cash flow": st.column_config.SelectboxColumn(options=["Payable", "Receivable"], required=True),
                              "Foreign amount": st.column_config.NumberColumn(min_value=0.0, max_value=1e12, format="%.2f", required=True),
                              "Budget rate": st.column_config.NumberColumn(min_value=.000001, max_value=1e6, format="%.5f", required=True,
                                                                           help="User-entered CAD per foreign currency unit."),
                          })


def scenario_table(book):
    rows = [{"Position": r.position.currency + " " + r.position.direction.lower(),
             "Rate": float(r.latest_rate), "Date": r.latest_day.isoformat(),
             "Reference CAD": float(r.reference), "Latest CAD": float(r.current),
             "Variance": float(r.variance), "Scenario CAD": float(r.scenario),
             "Scenario impact": float(r.impact)} for r in book.rows]
    rows.append({"Position": "Net CAD cash flow", "Rate": None, "Date": "", "Reference CAD": float(book.reference),
                 "Latest CAD": float(book.net), "Variance": float(book.variance),
                 "Scenario CAD": float(book.scenario), "Scenario impact": float(book.impact)})
    frame = pd.DataFrame(rows)
    numeric = [c for c in frame.columns if c not in {"Position","Rate","Date"}]
    styled = frame.style.format({**{c: "C${:,.0f}" for c in numeric}, "Rate": "{:.5f}"}, na_rep="")
    styled = styled.apply(lambda col: ["color: #137a60" if x > 0 else "color: #ba3f4c" if x < 0 else "" for x in col],
                          subset=["Variance", "Scenario impact"])
    st.dataframe(styled, hide_index=True, width="stretch")


def preset(shock):
    st.session_state.shocks = {c: float(shock) for c in w.CURRENCIES}
    for c in w.CURRENCIES:
        st.session_state[f"shock_{c}"] = float(shock)


def exposure_page():
    title, action = st.columns([3.2, 1.2], vertical_alignment="center")
    title.title("Exposure book")
    action.button("Ask analyst", type="primary", on_click=go, args=("AI Analyst", "Summarize the exposure book for a finance manager."))
    left, right = st.columns([3.15, 1.25], gap="medium")
    with left:
        with st.container(border=True, key="panel_positions"):
            st.subheader("Cash flow positions")
            edited = editable_positions()
            raw = edited.to_dict("records")
            try:
                positions = positions_from(raw)
                if len(positions) > 50:
                    raise ValueError("Maximum 50 positions.")
                st.session_state.inputs = raw
                st.session_state.input_error = None
            except ValueError as exc:
                st.session_state.input_error = str(exc)
                st.error(str(exc))
                return
        with st.container(border=True, key="panel_scenario"):
            st.subheader("Scenario analysis")
            basis, history = st.columns(2)
            basis.selectbox("Comparison", ["Budget rate", "Historical rate"], key="basis")
            if st.session_state.basis == "Historical rate":
                history.selectbox("Observations earlier", w.HORIZONS, key="horizon")
            presets = st.columns(5)
            for col, value in zip(presets, (-5, -2, 0, 2, 5)):
                col.button(f"{value:+d}%", key=f"preset_{value}", on_click=preset, args=(value,), width="stretch")
            used = tuple(dict.fromkeys(p.currency for p in positions))
            if used:
                for col, c in zip(st.columns(len(used)), used):
                    widget = f"shock_{c}"
                    if widget not in st.session_state:
                        st.session_state[widget] = st.session_state.shocks[c]
                    st.session_state.shocks[c] = col.number_input(f"{c} shock (%)", min_value=-50.0, max_value=50.0,
                                                              step=.5, key=widget)
            try:
                book = current_book()
            except ValueError as exc:
                st.error(str(exc))
                return
            scenario_table(book)
            st.download_button("Export CSV", data=w.export_csv(book, st.session_state.basis),
                               file_name="fx-exposure-scenarios.csv", mime="text/csv")
    with right:
        with st.container(border=True, key="panel_summary"):
            st.subheader("Exposure summary")
            st.markdown(f'<div class="fx-summary"><div class="label">Net CAD cash flow</div><div class="number">{cad(book.net)}</div>'
                        f'<div class="line">Payables<strong>{cad(book.payables)}</strong></div>'
                        f'<div class="line">Receivables<strong>{cad(book.receivables)}</strong></div></div>', unsafe_allow_html=True)
            def metric_class(v):
                return "fx-gain" if v>0 else "fx-loss" if v<0 else ""
            st.markdown(f'<div class="fx-metrics"><div><div class="label">Variance vs reference</div><div class="value {metric_class(book.variance)}">{cad(book.variance, True)}</div></div>'
                        f'<div class="line"><div class="label">Scenario impact</div><div class="value {metric_class(book.impact)}">{cad(book.impact, True)}</div></div>'
                        f'<div class="line"><div class="label">Scenario net cash flow</div><div class="value">{cad(book.scenario)}</div></div></div>', unsafe_allow_html=True)
        with st.container(border=True, key="panel_contribution"):
            st.subheader("Scenario contribution")
            contrib = pd.DataFrame([{"Currency": c, "Impact (CAD)": float(v)} for c, v in book.contributions().items()])
            if not contrib.empty:
                chart_height = max(180, 36 * len(contrib) + 60)
                chart = (alt.Chart(contrib).mark_bar(cornerRadius=2, size=22).encode(
                    x=alt.X("Impact (CAD):Q", title="CAD", axis=alt.Axis(format=",.0f")),
                    y=alt.Y("Currency:N", sort=None, title=None),
                    color=alt.condition(alt.datum["Impact (CAD)"] < 0, alt.value("#cc6774"), alt.value("#298a73")),
                    tooltip=["Currency", alt.Tooltip("Impact (CAD):Q", format=",.2f")]
                ).properties(height=chart_height).configure_view(strokeWidth=0))
                st.altair_chart(chart, width="stretch", height=chart_height)
        with st.expander("Calculation assumptions"):
            st.write("Indicative CAD translation only. Budget rates and shocks are user inputs. Excludes fees, hedging, settlement dates and contracted rates. Positive variance means improved net cash flow.")


def share_setting():
    # Explicit opt-in before sending user-entered amounts to a third party.
    key = "share_" + st.session_state.page.replace(" ", "_")
    if key not in st.session_state:
        st.session_state[key] = st.session_state.ai_share_book
    def change():
        st.session_state.ai_share_book = st.session_state[key]
    st.checkbox("Include exposure amounts in Gemini requests", key=key, on_change=change,
                help="If enabled, your entered amounts and scenario calculations are sent to Google Gemini. Use fictional data.")
    return st.session_state.ai_share_book


def context(book, share):
    return w.evidence(snapshot, st.session_state.currency, book if share else None,
                      st.session_state.basis, st.session_state.horizon)


def evidence_view(facts, sources):
    if not sources:
        return
    with st.expander("Supporting evidence", expanded=False):
        for key in sources:
            fact = facts[key]
            if key == "BOOK":
                st.write("Exposure book (hypothetical)")
                st.dataframe(pd.DataFrame([{"Metric": "Payables CAD", "Value": cad(w.decimal(fact["payables_cad"]))},
                    {"Metric": "Receivables CAD", "Value": cad(w.decimal(fact["receivables_cad"]))},
                    {"Metric": "Net CAD", "Value": cad(w.decimal(fact["net_cad"]))},
                    {"Metric": "Historical / budget variance", "Value": cad(w.decimal(fact["variance_cad"]), True)},
                    {"Metric": "Scenario impact", "Value": cad(w.decimal(fact["scenario_impact_cad"]), True)},
                    {"Metric": "Scenario net CAD", "Value": cad(w.decimal(fact["scenario_net_cad"]))}]),
                    hide_index=True, width="stretch")
                st.json(fact, expanded=False)
            elif "from_rate" in fact:
                st.write(f"{fact['currency']}/CAD · {fact['from_date']} to {fact['to_date']}")
                st.write(f"{rate(fact['currency'],fact['from_rate'])} to {rate(fact['currency'],fact['to_rate'])} ({pct(fact['return_pct'])})")
            else:
                st.write(f"{fact['name']} · {fact['date']} · {fact['value']:,.4f} {fact['unit']}")
            st.caption(key)


def show_commentary(value, facts):
    if getattr(value, "model", None):
        st.caption(f"Gemini · {value.model}")
    plain(value.summary)
    st.markdown("**Business implications**")
    plain(value.implications)
    st.markdown("**Economic context / limitations**")
    plain(value.context)
    evidence_view(facts, value.sources)


def show_research_response(value, facts):
    # Streamlit hot reload changes the module's class identity. Persist plain
    # dictionaries and also accept earlier session-local dataclass responses.
    if is_dataclass(value):
        value = asdict(value)
    if isinstance(value, dict) and {"answer", "sources", "mode"} <= value.keys():
        if value.get("model"):
            st.caption(f"Gemini · {value['model']}")
        elif value.get("origin") == "warehouse":
            st.caption("Verified warehouse calculation")
        elif value.get("origin") == "capability_check":
            st.caption("Local capability check")
        plain(value["answer"])
        evidence_view(facts, value["sources"])
    elif isinstance(value, dict) and {"summary", "implications", "context", "sources"} <= value.keys():
        if value.get("model"):
            st.caption(f"Gemini · {value['model']}")
        for key in ("summary", "implications", "context"):
            if value.get(key):
                plain(value[key])
        evidence_view(facts, value["sources"])
    else:
        plain(str(value))


def market_page():
    st.title("Market briefing")
    book = current_book()
    left, right = st.columns([1.7, 1], gap="medium")
    with right:
        with st.container(border=True, key="panel_currencies"):
            st.subheader("Currency moves")
            st.selectbox("Currency focus", w.CURRENCIES, key="currency")
            moves = []
            for c in w.CURRENCIES:
                r = w.past_rate(snapshot,c,0)
                change = w.movement(snapshot,c)["return_pct"] if len(snapshot.rates[c]) > 5 else None
                moves.append({"Currency": c + "/CAD", "Latest": rate(c,r.value), "5 obs.": pct(change)})
            st.dataframe(pd.DataFrame(moves), hide_index=True, width="stretch")
        with st.container(border=True, key="panel_economic"):
            st.subheader("Economic reference data")
            econ = []
            for sid, label in [("V39079","Overnight target"),("BD.CDN.2YR.DQ.YLD","2Y bond yield"),
                               ("BD.CDN.10YR.DQ.YLD","10Y bond yield"),("CEER_BROADN","Effective CAD index"),
                               ("W.ENER","Energy index"),("INFLATION_CPITOTAL_NSA_YY","CPI (YoY)")]:
                item, spec = snapshot.indicators[sid], SERIES[sid]
                econ.append({"Indicator": label, "Value": f"{item.value:,.2f}" + ("%" if spec.unit=="Percent" else ""),
                             "Observation": item.day.strftime("%Y-%m" if spec.frequency=="Monthly" else "%Y-%m-%d")})
            st.dataframe(pd.DataFrame(econ), hide_index=True, width="stretch")
    with left:
        with st.container(border=True, key="panel_briefing"):
            c = st.session_state.currency
            try:
                m = w.movement(snapshot,c)
            except ValueError:
                st.info("Insufficient observations for this currency briefing.")
                return
            st.subheader(c+"/CAD")
            st.caption(f"{m['from_date']} to {m['to_date']}")
            st.markdown(f'<div class="fx-fact">{rate(c,m["from_rate"])} → {rate(c,m["to_rate"])} CAD per {c} &nbsp; ({pct(m["return_pct"])})</div>',
                        unsafe_allow_html=True)
            st.write(f"Latest daily move: {pct(m['daily_return_pct'])}")
            positions = positions_from(st.session_state.inputs)
            matching = [p for p in positions if p.currency == c]
            if matching:
                st.metric("Historical exposure impact", cad(w.historical_impact(snapshot, positions,c), True))
            else:
                st.write("No matching positions in the exposure book.")
            share = share_setting()
            facts = context(book, share)
            fingerprint = gemini.cache_key(MODEL,"briefing",c,facts,fallback_model=FALLBACK_MODEL)
            cache = st.session_state.brief_cache
            if KEY:
                if st.button("Regenerate briefing"):
                    cache.pop(fingerprint,None)
                if fingerprint not in cache:
                    with st.spinner("Generating market briefing..."):
                        try:
                            cache[fingerprint] = gemini.generate(KEY,MODEL,"briefing",c,facts,fallback_model=FALLBACK_MODEL)
                        except gemini.GeminiError as exc:
                            cache[fingerprint] = str(exc)
                    while len(cache) > 24:
                        cache.pop(next(iter(cache)))
                result = cache[fingerprint]
                if isinstance(result, gemini.Commentary):
                    show_commentary(result, facts)
                else:
                    st.warning(result)
                    factual_brief(c,m)
            else:
                factual_brief(c,m)
                st.caption("Gemini not configured")
            st.button("Research this move", type="primary", on_click=go,
                      args=("AI Analyst", f"Explain the five-observation {c}/CAD move and relevant business implications."))


def factual_brief(c,m):
    change = m["return_pct"]
    word = "strengthened" if change > 0 else "weakened" if change < 0 else "was unchanged"
    plain(f"{c} {word} against CAD over the selected window. "
          + ("A higher CAD-per-foreign-unit quote raises the CAD cost of payables and value of receipts."
             if change > 0 else "A lower quote reduces the CAD cost of payables and value of receipts."
             if change < 0 else "The start and end exchange rates are equal."))
    plain("Economic indicators provide context, not evidence of causal drivers.")


QUESTIONS = ["Summarize the exposure book for a finance manager.",
             "Which currency contributes most to the scenario result?",
             "Explain the latest five-observation currency move.",
             "Which economic indicators are available?"]


def research_page():
    st.title("AI Analyst")
    book = current_book()
    chat, side = st.columns([2.25,1], gap="medium")
    with side:
        with st.container(border=True, key="panel_research_context"):
            st.subheader("Research context")
            st.selectbox("Currency focus", w.CURRENCIES, key="currency")
            share = share_setting()
            st.write(f"Positions: {len(book.rows)}")
            st.write(f"Net CAD: {cad(book.net)}")
            st.button("Edit exposure book", on_click=go, args=("Exposure book",))
        with st.container(border=True, key="panel_research_questions"):
            st.subheader("Research questions")
            for i, question in enumerate(QUESTIONS):
                if st.button(question, key=f"q{i}", width="stretch"):
                    st.session_state.pending_question = question
            if st.button("New conversation"):
                st.session_state.conversation = []
                st.session_state.pending_question = None
    with chat:
        with st.container(border=True, key="panel_conversation"):
            st.subheader("Research conversation")
            if not KEY:
                st.info("Set GEMINI_API_KEY in the local .env to enable research.")
            # Create the message region before the input. New messages are appended
            # to this same region, even though the input has already been rendered.
            messages = st.container(height=480, border=False, key="research_messages", autoscroll=True)
            with messages:
                for entry in st.session_state.conversation:
                    with st.chat_message("user"):
                        plain(entry["question"])
                    with st.chat_message("assistant"):
                        show_research_response(entry["response"], entry["facts"])
            question = st.chat_input("Ask about FX or the exposure book", max_chars=1500)
            pending = st.session_state.pending_question
            st.session_state.pending_question = None
            question = question or pending
            if question:
                facts = context(book, share)
                local_book_question = question in QUESTIONS[:2]
                with messages.chat_message("user"):
                    plain(question)
                with messages.chat_message("assistant"):
                    if local_book_question and (not share or not KEY or question == QUESTIONS[1]):
                        facts = context(book, True)  # local only, never sent to Gemini
                        result = gemini.local_exposure_research(question, facts["BOOK"])
                    else:
                        result = gemini.local_research(question, facts)
                        if result is None:
                            with st.spinner("Researching available warehouse evidence..."):
                                try:
                                    result = analyst.answer_question(KEY, MODEL, st.session_state.currency, facts, question,
                                                             fallback_model=FALLBACK_MODEL,
                                                             history=gemini.conversation_history(st.session_state.conversation, allow_book=share))
                                except gemini.ValidationError:
                                    if local_book_question:
                                        result = gemini.local_exposure_research(question, facts["BOOK"], fallback=True)
                                    else:
                                        result = "I couldn't produce a fully verified answer. Try rephrasing your question or narrowing it to one currency or indicator."
                                except gemini.GeminiError as exc:
                                    result = gemini.local_exposure_research(question, facts["BOOK"], fallback=True) if local_book_question else str(exc)
                    if is_dataclass(result):
                        result = asdict(result)
                    show_research_response(result, facts)
                    st.session_state.conversation.append({"question":question,"response":result,"facts":facts,"currency":st.session_state.currency})
                    st.session_state.conversation = st.session_state.conversation[-20:]


try:
    if st.session_state.page == "Exposure book":
        exposure_page()
    elif st.session_state.input_error:
        st.warning("Complete the exposure book inputs before switching pages.")
        st.button("Return to exposure book", on_click=go, args=("Exposure book",))
    elif st.session_state.page == "Market briefing":
        market_page()
    else:
        research_page()
except ValueError as exc:
    st.error(str(exc))

with st.expander("Data source"):
    st.write(sync_status)
    st.write("Bank of Canada Valet indicative daily averages. Actual observation dates are shown with the data.")
    st.write("GitHub synchronization runs when the app opens or reruns, with a five-minute cache.")
