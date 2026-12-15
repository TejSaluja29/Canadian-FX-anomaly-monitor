"""Offline tests of the workbench, Gemini contract, and Streamlit navigation."""
from datetime import date, timedelta
from decimal import Decimal
import json

import duckdb
import pytest
import requests

from src import analyst, gemini, workbench as w
from src.series_catalog import SERIES


@pytest.fixture
def warehouse(tmp_path):
    path = tmp_path / "test.duckdb"
    today = date(2026, 12, 11)
    with duckdb.connect(str(path)) as con:
        con.execute("""CREATE TABLE fact_currency_risk(series_id VARCHAR, observation_date DATE,
            source_value DOUBLE, daily_return_pct DOUBLE, rolling_stddev_30 DOUBLE,
            anomaly_flag BOOLEAN, severity_sd DOUBLE)""")
        con.execute("""CREATE TABLE fact_market_observation(series_id VARCHAR, observation_date DATE,
            source_value DOUBLE, period_return_pct DOUBLE, period_change_pp DOUBLE, category VARCHAR)""")
        rates = []
        for c in w.CURRENCIES:
            for i in range(127):
                value = round((1.4 if c=="USD" else 1.5) + i/1000, 3)
                rates.append(("FX"+c+"CAD", today-timedelta(days=126-i), value, .1, .3, False, .5))
        con.executemany("INSERT INTO fact_currency_risk VALUES (?,?,?,?,?,?,?)",rates)
        con.executemany("INSERT INTO fact_market_observation VALUES (?,?,?,?,?,?)",
                        [(sid,today,2.5,None,.25,SERIES[sid].category) for sid in w.ECONOMIC_SERIES]
                        + [(r[0],r[1],r[2],r[3],None,"fx") for r in rates])
        con.execute("CREATE TABLE raw_observation AS SELECT * FROM fact_market_observation")
    return path


def test_exposure_budget_and_independent_shocks(warehouse):
    snap = w.load_snapshot(warehouse)
    positions = [w.Position.create("USD","Payable",250000,1.4),
                 w.Position.create("EUR","Receivable",100000,1.5)]
    book = w.calculate_book(snap,positions,{"USD":5,"EUR":-2})
    assert book.net == book.receivables-book.payables
    assert book.rows[0].current == Decimal("381500.000")
    assert book.rows[1].current == Decimal("162600.000")
    assert book.variance == Decimal("-18900.000")
    assert book.impact == Decimal("-22327.00000")
    assert sum(book.contributions().values()) == book.impact
    assert book.scenario == book.net+book.impact
    assert "scenario_cash_flow_impact_cad" in w.export_csv(book,"Budget rate")


def test_history_and_privacy(warehouse):
    snap=w.load_snapshot(warehouse)
    positions=[w.Position.create("USD","Payable",1000,1.4)]
    book=w.calculate_book(snap,positions,{},"Historical rate",5)
    assert book.reference == Decimal("-1521.000")
    assert book.variance == Decimal("-5.000")
    assert w.historical_impact(snap,positions,"USD") == book.variance
    assert "BOOK" not in w.evidence(snap,"USD")
    assert "BOOK" in w.evidence(snap,"USD",book)
    assert w.movement(snap,"USD")["return_pct"] == pytest.approx(100*(1.526/1.521-1))


@pytest.mark.parametrize("amount,budget",[(float("nan"),1),(1,0),(-1,1),(1,float("inf"))])
def test_invalid_position(amount,budget):
    with pytest.raises(ValueError):
        w.Position.create("USD","Payable",amount,budget)


def test_invalid_shock_and_empty_book(warehouse):
    snap=w.load_snapshot(warehouse)
    with pytest.raises(ValueError):
        w.calculate_book(snap,[w.Position.create("USD","Payable",1,1)],{"USD":51})
    assert w.calculate_book(snap,[],{}).net == 0


def response(payload,status=200,reason="STOP"):
    class Response:
        status_code=status
        def json(self):
            return {"candidates":[{"finishReason":reason,"content":{"parts":[{"text":json.dumps(payload)}]}}]}
    return Response()


def test_gemini_grounding_and_cache(warehouse):
    snap=w.load_snapshot(warehouse)
    facts=w.evidence(snap,"USD")
    calls=[]
    result={"summary":"The US dollar strengthened.","implications":"Payables become more costly.",
            "context":"No causal evidence is available.","sources":["FX_USD","V39079"]}
    def fake(url, **kwargs):
        calls.append((url,kwargs))
        return response(result)
    out=gemini.generate("fake-key",gemini.DEFAULT_MODEL,"briefing","USD",facts,post=fake)
    assert out.sources == ("FX_USD","V39079")
    assert "fake-key" not in calls[0][0]
    assert calls[0][1]["headers"]["x-goog-api-key"]=="fake-key"
    body=json.loads(calls[0][1]["json"]["contents"][0]["parts"][0]["text"])
    expected={k:v for k,v in facts.items() if not (k.startswith("FX_") and k.count("_")==2) or k.startswith("FX_USD_")}
    assert body["evidence"]==expected and "BOOK" not in body["evidence"]
    assert "FX_USD_21" in body["evidence"] and "FX_EUR_21" not in body["evidence"]
    assert gemini.cache_key("m","briefing","USD",facts)!=gemini.cache_key("m","briefing","EUR",facts)
    changed=dict(facts); changed["FX_USD"]={"value":1.0}
    assert gemini.cache_key("m","briefing","USD",facts)!=gemini.cache_key("m","briefing","USD",changed)


@pytest.mark.parametrize("changes",[{"summary":"Invented 12%"},{"sources":["NOT_PRESENT"]},{"sources":[]},{"context":""}])
def test_rejects_unverified_model_output(changes):
    data={"summary":"Higher rate.","implications":"Higher cost.","context":"No causal claim.","sources":["FX_USD"]}
    with pytest.raises(gemini.GeminiError):
        gemini.validate_answer(data|changes,{"FX_USD":{}})


def test_verified_numeric_references_and_maturity_labels(warehouse):
    facts = w.evidence(w.load_snapshot(warehouse), "USD")
    yield_id = "BD.CDN.2YR.DQ.YLD"
    result = {"summary": "The 2-year yield is [[BD.CDN.2YR.DQ.YLD:value]].",
              "implications": "USD moved [[FX_USD:return_pct]] percent.",
              "context": "Observation date [[BD.CDN.2YR.DQ.YLD:date]].", "sources": [yield_id, "FX_USD"]}
    output = gemini.validate_answer(result, facts)
    assert f"{facts[yield_id]['value']:.2f}%" in output.summary
    assert f"{facts['FX_USD']['return_pct']:.2f}%" in output.implications
    assert "% percent" not in output.implications
    assert facts[yield_id]["date"] in output.context
    for text in ("Invented 50%", "[[FX_USD:no_such_field]]", "[[V39079:value]]", "30-year yield"):
        with pytest.raises(gemini.ValidationError):
            gemini.validate_answer(result | {"summary": text}, facts)


def test_retry_once_after_unverified_response(warehouse):
    facts = w.evidence(w.load_snapshot(warehouse), "USD")
    valid = {"summary": "USD moved [[FX_USD:return_pct]].", "implications": "Cash conversion changes.",
             "context": "No causal evidence.", "sources": ["FX_USD"]}
    calls = []
    def fake(*args, **kwargs):
        calls.append(kwargs)
        return response(valid | {"summary": "Invented 99%"} if len(calls) == 1 else valid)
    output = gemini.generate("secret", "model", "research", "USD", facts, post=fake)
    assert len(calls) == 2 and "99%" not in output.summary and "[[" not in output.summary


def test_local_research_catalog_and_greeting(warehouse):
    facts = w.evidence(w.load_snapshot(warehouse), "USD")
    result = gemini.local_research("Which economic indicators are available?", facts)
    assert set(result.sources) == set(w.ECONOMIC_SERIES)
    assert "2-year" in result.summary and "10-year" in result.summary
    assert gemini.local_research("Hello!", facts).startswith("Hello!")
    assert gemini.local_research("Explain the USD move", facts) is None


def test_gemini_errors_are_sanitized():
    with pytest.raises(gemini.GeminiError,match="HTTP 429"):
        gemini.generate("secret", "model", "research", "USD", {}, post=lambda *a,**k:response({},429))
    def fail(*a,**k):
        raise requests.ConnectionError("secret header")
    with pytest.raises(gemini.GeminiError,match="unavailable") as exc:
        gemini.generate("secret","model","research","USD",{},post=fail)
    assert "secret" not in str(exc.value)


def test_temporary_gemini_service_failure_retries_once(monkeypatch):
    monkeypatch.setattr(gemini.time, "sleep", lambda _: None)
    facts = {"FX_USD": {}}
    valid = {"summary": "USD moved.", "implications": "Cash conversion changes.",
             "context": "No causal evidence.", "sources": ["FX_USD"]}
    calls = []
    def recover(*args, **kwargs):
        calls.append(1)
        return response({}, 503) if len(calls) == 1 else response(valid)
    assert gemini.generate("secret", "model", "research", "USD", facts, post=recover).sources == ("FX_USD",)
    assert len(calls) == 2
    calls.clear()
    def unavailable(*args, **kwargs):
        calls.append(1)
        return response({}, 503)
    with pytest.raises(gemini.TemporaryServiceError, match="HTTP 503"):
        gemini.generate("secret", "model", "research", "USD", facts, post=unavailable)
    assert len(calls) == 2


def test_gemini_fallback_reports_actual_model_and_respects_quota(monkeypatch):
    monkeypatch.setattr(gemini.time, "sleep", lambda _: None)
    facts = {"FX_USD": {"to_rate": 1.4371}}
    good = {"summary": "The rate is [[FX_USD:to_rate]].", "implications": "Cash conversion changes.",
            "context": "No causal evidence.", "sources": ["FX_USD"]}
    calls = []
    def recover(url, **kwargs):
        calls.append(url)
        return response({}, 503) if len(calls) == 1 else response(good)
    out = gemini.generate("secret", "primary", "research", "USD", facts, fallback_model="alternate", post=recover)
    assert len(calls) == 2 and calls[0].endswith("primary:generateContent") and calls[1].endswith("alternate:generateContent")
    assert out.model == "alternate" and "1.4371" in out.summary
    assert gemini.cache_key("primary", "research", "USD", facts) != gemini.cache_key("primary", "research", "USD", facts, fallback_model="alternate")
    calls.clear()
    def quota(url, **kwargs):
        calls.append(url)
        return response({}, 429)
    with pytest.raises(gemini.GeminiError, match="HTTP 429"):
        gemini.generate("secret", "primary", "research", "USD", facts, fallback_model="alternate", post=quota)
    assert len(calls) == 1


def test_exposure_summary_uses_narrow_reference_payload(warehouse):
    snap = w.load_snapshot(warehouse)
    book = w.calculate_book(snap, [w.Position.create("USD", "Payable", 100000, 1.4)], {"USD": 2})
    facts = w.evidence(snap, "USD", book)
    payload = {}
    def fake(url, **kwargs):
        payload.update(json.loads(kwargs["json"]["contents"][0]["parts"][0]["text"]))
        return response({"summary": "Net cash flow is [[BOOK:net_cad]].", "implications": "A negative net flow implies outflow.",
                         "context": "Hypothetical translation.", "sources": ["BOOK"]})
    answer = gemini.generate("secret", "model", "research", "USD", facts, "Summarize the exposure book for a finance manager.", post=fake)
    assert set(payload["evidence"]) == {"BOOK"}
    assert payload["evidence"]["BOOK"]["positions"] == [{"currency": "USD", "direction": "Payable"}]
    assert "[[BOOK:net_cad]]" in payload["available_reference_tokens"]
    assert "100000" not in json.dumps(payload["evidence"])
    assert gemini.reference_value(facts["BOOK"], "net_cad") in answer.summary
    assert answer.model == "model"


def test_local_exposure_answers_are_deterministic(warehouse):
    snap = w.load_snapshot(warehouse)
    positions = [w.Position.create("USD", "Payable", 100, 1.50), w.Position.create("EUR", "Receivable", 50, 1.50)]
    book = w.calculate_book(snap, positions, {"USD": 5, "EUR": 1})
    facts = w.evidence(snap, "USD", book)["BOOK"]
    summary = gemini.local_exposure_research("Summarize the exposure book for a finance manager.", facts, fallback=True)
    assert summary.sources == ("BOOK",) and "locally calculated result" in summary.summary
    assert gemini.reference_value(facts, "net_cad") in summary.summary
    largest = gemini.local_exposure_research("Which currency contributes most to the scenario result?", facts)
    assert "USD" in largest.summary and "-C$" in largest.summary


def test_chat_natural_and_grounded_response_contract():
    facts = {"FX_USD": {"to_rate": 1.4371}}
    greeting = gemini.validate_chat_answer({"answer": "Nice to meet you!", "mode": "conversation", "sources": []}, facts)
    assert greeting.answer == "Nice to meet you!" and not greeting.sources
    explained = gemini.validate_chat_answer({"answer": "A payable is money a business owes.", "mode": "concept", "sources": []}, facts)
    assert explained.mode == "concept"
    grounded = gemini.validate_chat_answer({"answer": "USD/CAD is [[FX_USD:to_rate]].", "mode": "analysis", "sources": ["FX_USD"]}, facts)
    assert grounded.answer == "USD/CAD is 1.4371." and grounded.references == ("FX_USD:to_rate",)
    refusal = gemini.validate_chat_answer({"answer": "I don't have a live trading quote.", "mode": "unavailable", "sources": []}, facts)
    assert refusal.mode == "unavailable"
    for invalid in ({"answer": "USD/CAD is 999.", "mode": "conversation", "sources": []},
                    {"answer": "The dollar rose.", "mode": "analysis", "sources": []},
                    {"answer": "Wrong source.", "mode": "analysis", "sources": ["UNKNOWN"]},
                    {"answer": "[[FX_USD:to_rate]]", "mode": "concept", "sources": []}):
        with pytest.raises(gemini.ValidationError):
            gemini.validate_chat_answer(invalid, facts)


def test_chat_history_privacy_and_followup():
    earlier = [{"question": "What happened to EUR?", "response": {"answer": "EUR strengthened by 0.71%."}, "facts": {"FX_EUR": {}}, "currency": "EUR"},
               {"question": "How much do I owe?", "response": {"answer": "C$359,275.00 in payables."}, "facts": {"BOOK": {}}, "currency": "USD"}]
    history = gemini.conversation_history(earlier, allow_book=False)
    assert len(history) == 1 and history[0]["currency_focus"] == "EUR" and "strengthened" in history[0]["answer"]
    assert "359" not in json.dumps(history) and "0.71" not in json.dumps(history)
    assert len(gemini.conversation_history(earlier, allow_book=True)) == 2
    calls = []
    def fake(*args, **kwargs):
        calls.append(json.loads(kwargs["json"]["contents"][0]["parts"][0]["text"]))
        return response({"answer": "A stronger euro increases CAD payables.", "mode": "analysis", "sources": ["FX_EUR"]})
    reply = gemini.generate("secret", "model", "chat", "USD", {"FX_EUR": {}}, "What does that mean for my payables?", history=history, post=fake)
    assert reply.mode == "analysis" and calls[0]["recent_conversation"] == history
    assert calls[0]["currency_focus"] == "EUR"
    assert "BOOK" not in calls[0]["evidence"]


def test_followup_uses_previous_currency_after_dropdown_changes():
    facts = {"FX_EUR": {}, "FX_USD": {}}
    history = [{"question": "How did EUR/CAD move?", "answer": "The euro strengthened.", "currency_focus": "EUR"}]
    calls = []
    def fake(*args, **kwargs):
        content = json.loads(kwargs["json"]["contents"][0]["parts"][0]["text"])
        calls.append(content)
        source = "FX_USD" if len(calls) == 1 else "FX_EUR"
        return response({"answer": "A stronger foreign currency increases importer costs.", "mode": "analysis", "sources": [source]})
    result = gemini.generate("secret", "model", "chat", "USD", facts, "What does that movement mean for an importer?", history=history, post=fake)
    assert result.sources == ("FX_EUR",) and len(calls) == 2
    assert all(c["currency_focus"] == "EUR" for c in calls)
    assert gemini.followup_currency("What does that mean for USD?", history, facts) is None
    assert gemini.followup_currency("What is the latest CPI rate?", history, facts) is None
    assert gemini.followup_currency("What does that mean?", [{"question": "Compare EUR and USD", "answer": "Both rose."}], facts) is None


@pytest.mark.parametrize("question,ref", [
    ("Give me the latest USD exchange rate.", "FX_USD:to_rate"),
    ("What is the percentage return for USD over twenty-one observations?", "FX_USD_21:return_pct"),
    ("Show the total CAD equivalent of payables in my book.", "BOOK:payables_cad"),
    ("What is the current total value of receivables in CAD?", "BOOK:receivables_cad"),
    ("What is my net CAD cash flow in the book?", "BOOK:net_cad"),
    ("Calculate the historical CAD impact over five observations on USD exposure positions.", "BOOK:impact_5_observations_usd_cad"),
    ("What is the latest policy rate?", "V39079:value"),
])
def test_hybrid_exact_values_no_api(warehouse, question, ref):
    snap=w.load_snapshot(warehouse)
    book=w.calculate_book(snap,[w.Position.create("USD","Payable",250000,1.4),w.Position.create("EUR","Receivable",100000,1.5)],{"USD":5,"EUR":-2})
    facts=w.evidence(snap,"EUR",book)
    def forbidden(*args,**kwargs):
        pytest.fail("A verified direct lookup should not call Gemini")
    reply=analyst.answer_question("","unused","EUR",facts,question,post=forbidden)
    source,field=ref.split(":")
    assert reply.origin=="warehouse" and reply.model is None
    assert reply.sources==(source,) and ref in reply.references
    assert gemini.reference_value(facts[source],field) in reply.answer


def test_hybrid_implications_summary_and_privacy(warehouse):
    snap=w.load_snapshot(warehouse)
    book=w.calculate_book(snap,[w.Position.create("USD","Payable",250000,1.4),w.Position.create("EUR","Receivable",100000,1.5)],{"USD":5,"EUR":-2})
    facts=w.evidence(snap,"USD",book)
    history=[{"question":"How did EUR/CAD move over twenty-one observations?","answer":"EUR strengthened.","currency_focus":"EUR"}]
    result=analyst.answer_question("","unused","USD",facts,"What does that movement mean for an importer paying the foreign currency?",history=history)
    assert result.sources==("FX_EUR_21",) and "higher CAD payment costs" in result.answer
    result=analyst.answer_question("","unused","USD",facts,"Summarize the exposure book for management.")
    assert {"BOOK:payables_cad","BOOK:receivables_cad","BOOK:net_cad","BOOK:variance_cad","BOOK:scenario_impact_cad"} <= set(result.references)
    assert "reduces" in result.answer and "not forecasts" in result.answer
    public=w.evidence(snap,"USD")
    result=analyst.answer_question("","unused","USD",public,"How much do I owe personally in my exposure book?")
    assert result.mode=="unavailable" and not result.sources
    assert "BOOK" not in analyst.narrow_evidence("What is a foreign currency payable?","USD",facts,[])
    assert analyst.local_answer("What is the current CAD/USD rate?","USD",facts) is None
    assert analyst.local_answer("What's the change in USD over the last seven calendar days?","USD",facts) is None


def test_hybrid_model_schema_and_complex_questions(warehouse):
    facts=w.evidence(w.load_snapshot(warehouse),"USD")
    calls=[]
    def post(url,**kwargs):
        p=kwargs["json"]
        data=json.loads(p["contents"][0]["parts"][0]["text"])
        allowed=p["generationConfig"]["responseJsonSchema"]["properties"]["sources"]["items"]["enum"]
        assert set(allowed)==set(data["evidence"])
        calls.append(data)
        return response({"answer":"I can explain currency settlement concepts.","mode":"concept","sources":[]})
    for q in ("What is a foreign currency payable?","Why did USD strengthen relative to EUR?","How are you today?"):
        assert analyst.local_answer(q,"USD",facts) is None
        reply=analyst.answer_question("test","model","USD",facts,q,post=post)
        assert reply.origin=="gemini" and reply.model=="model"
    assert len(calls)==3


def test_hybrid_second_pass_indicator_supplier_and_scenario(warehouse):
    snap=w.load_snapshot(warehouse)
    book=w.calculate_book(snap,[w.Position.create("USD","Payable",1000,1.3)],{"USD":2})
    facts=w.evidence(snap,"EUR",book)
    r=analyst.answer_question("","unused","EUR",facts,"Give the most recent CEER index excluding the US dollar.")
    assert r.sources==("CEER_BROADN_XUS",) and "CEER_BROADN_XUS:value" in r.references
    history=[{"question":"How did the USD change over five observations?","answer":"USD strengthened.","currency_focus":"USD"}]
    r=analyst.answer_question("","unused","EUR",facts,"What does that mean for payments to our vendors?",history=history)
    assert r.sources==("FX_USD",) and "higher CAD payment costs" in r.answer
    r=analyst.answer_question("","unused","EUR",facts,"Why does our base net cash flow differ from the shocked scenario, and is this a forecast?")
    assert {"BOOK:net_cad","BOOK:scenario_net_cad","BOOK:scenario_impact_cad"} <= set(r.references) and "not a forecast" in r.answer


def test_transport_timeout_retries_with_bound_and_no_secret(monkeypatch):
    calls=[]
    monkeypatch.setattr(gemini.time,"sleep",lambda *_:None)
    def post(url,**kwargs):
        calls.append(url)
        if len(calls)==1:
            raise requests.ConnectTimeout("hidden secret request details")
        return response({"answer":"A payable is an obligation; CAD settlement cost depends on the exchange rate.","mode":"concept","sources":[]})
    r=gemini.generate("key","primary","chat","USD",{},"What is a payable?",fallback_model="secondary",post=post)
    assert r.model=="secondary" and len(calls)==2
    assert "hidden secret" not in r.answer


def test_evaluation_checkpoint_resume_and_lock_recovery(tmp_path,monkeypatch):
    from pathlib import Path
    from src import evaluate_ai as e
    case=e.Case("01","numeric","Latest USD rate?","Correct rate.")
    meta={"warehouse_sha256":"example","prompt_version":"8","primary_model":"test","fallback_model":"","suite":"baseline","system":"hybrid_analyst"}
    record={"id":"01","question":case.question,"rubric":case.rubric,"status":"completed","required_sources":[],"required_references":[],"mode_match":True,"attempts":[],"response":{"origin":"warehouse"},"elapsed_seconds":0.001,"request_seconds":0}
    target=tmp_path/"eval.json"
    replace=Path.replace
    attempts=[]
    def transient(self,dest):
        attempts.append(dest)
        if len(attempts)==1:
            raise PermissionError("simulated sharing lock")
        return replace(self,dest)
    monkeypatch.setattr(Path,"replace",transient)
    monkeypatch.setattr(e.time,"sleep",lambda *_:None)
    e.checkpoint(target,meta,[record])
    assert len(attempts)==2
    prior,records=e.resume_checkpoint(target,meta,[case])
    assert records==[record] and prior["resumed_utc"]
    with pytest.raises(ValueError):
        e.resume_checkpoint(target,{**meta,"warehouse_sha256":"changed"},[case])


def test_streamlit_navigation_and_brief_cache(warehouse, monkeypatch):
    from streamlit.testing.v1 import AppTest
    monkeypatch.setenv("FX_DUCKDB_PATH",str(warehouse))
    monkeypatch.setenv("FX_GITHUB_REPOSITORY","")
    monkeypatch.setenv("FX_GITHUB_TOKEN","")
    monkeypatch.setenv("GEMINI_API_KEY","fake-test-key")
    calls=[]
    keyword_calls=[]
    def fake(*args,**kwargs):
        calls.append(args)
        keyword_calls.append(kwargs)
        return gemini.Commentary("The currency moved.","Implications depend on exposure.","No causal evidence.",("FX_USD",))
    monkeypatch.setattr(gemini,"generate",fake)
    app=AppTest.from_file(str(w.ROOT/"app.py"),default_timeout=30).run()
    assert not app.exception
    app.radio(key="page").set_value("Market briefing").run()
    assert not app.exception and len(calls)==1
    assert "BOOK" not in calls[0][4]
    app.run()
    assert not app.exception and len(calls)==1
    app.checkbox(key="share_Market_briefing").check().run()
    assert not app.exception and len(calls)==2 and "BOOK" in calls[1][4]
    app.radio(key="page").set_value("AI Analyst").run()
    assert not app.exception
    app.button(key="q2").click().run()
    assert not app.exception and len(calls)==3
    assert calls[2][2] == "chat"
    app.button(key="q3").click().run()
    assert not app.exception and len(calls)==3
    assert "Available economic indicators" in app.session_state.conversation[-1]["response"]["summary"]
    app.checkbox(key="share_AI_Analyst").uncheck().run()
    app.button(key="q3").click().run()
    assert not app.exception and len(calls)==3
    app.button(key="q1").click().run()
    assert not app.exception and len(calls)==3
    assert "Calculated from your local exposure book" in app.session_state.conversation[-1]["response"]["summary"]
    app.chat_input[0].set_value("What does that mean?").run()
    assert not app.exception and len(calls)==4
    assert keyword_calls[-1]["history"] and all("BOOK" not in str(turn) for turn in keyword_calls[-1]["history"])
    app.run()
    assert not app.exception
    app.radio(key="page").set_value("Exposure book").run()
    assert not app.exception
def test_github_artifact_sync(warehouse, tmp_path, monkeypatch):
    """Use a real compressed synthetic DuckDB artifact and a fake GitHub transport."""
    from src import workbench_sync as sync
    import io
    import zipfile
    calls=[]
    out=io.BytesIO()
    with zipfile.ZipFile(out,"w",zipfile.ZIP_DEFLATED) as z:
        z.write(warehouse,"canada_fx.duckdb")
    class Response:
        def __init__(self,data=None,status=200,headers=None,content=b""):
            self.data,self.status_code,self.headers,self.content=data,status,headers or {},content
        def __enter__(self): return self
        def __exit__(self,*_): return False
        def raise_for_status(self):
            if self.status_code>=400: raise requests.HTTPError()
        def json(self): return self.data
        def iter_content(self,_): yield self.content
    def fake(url,**kwargs):
        calls.append((url,kwargs))
        if url.endswith("/repos/test/repo"):
            return Response({"default_branch":"main"})
        if "/workflows/" in url:
            return Response({"workflow_runs":[
                {"id":99,"head_branch":"main","status":"completed","conclusion":"success","event":"pull_request"},
                {"id":42,"head_branch":"main","status":"completed","conclusion":"success","event":"schedule"}]})
        if "/runs/42/artifacts" in url:
            return Response({"artifacts":[{"id":7,"name":"fx-warehouse","expired":False}]})
        if url.endswith("/artifacts/7/zip"):
            return Response(status=302,headers={"Location":"https://storage.example.test/signed"})
        if url=="https://storage.example.test/signed":
            assert "headers" not in kwargs
            return Response(content=out.getvalue())
        raise AssertionError(url)
    monkeypatch.setattr(sync.requests,"get",fake)
    dest=tmp_path/"downloaded.duckdb";marker=tmp_path/"marker.json"
    assert sync.sync_warehouse("test/repo","fake",dest,marker)=="GitHub run 42"
    assert w.load_snapshot(dest)==w.load_snapshot(warehouse)
    assert json.loads(marker.read_text())["artifact_id"]==7
    n=len([c for c in calls if c[0].endswith("/zip")])
    sync.sync_warehouse("test/repo","fake",dest,marker)
    assert len([c for c in calls if c[0].endswith("/zip")])==n
    # Failure cannot replace the last usable artifact.
    old=dest.read_bytes()
    monkeypatch.setattr(sync.requests,"get",lambda *a,**k:Response(status=403))
    with pytest.raises(requests.HTTPError):
        sync.sync_warehouse("test/repo","fake",dest,marker)
    assert dest.read_bytes()==old
