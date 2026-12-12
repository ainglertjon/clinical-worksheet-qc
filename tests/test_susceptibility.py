"""Offline tests for the susceptibility (BMD worksheet) module. No API key needed."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cwqc.susceptibility import extract as X  # noqa: E402
from cwqc.susceptibility import rules as R  # noqa: E402
from cwqc.susceptibility.__main__ import main  # noqa: E402
from cwqc.susceptibility.schema import WORKSHEET_SCHEMA  # noqa: E402

DATA = ROOT / "data" / "susceptibility"


def test_mock_pipeline_matches_answer_key(tmp_path):
    main([str(DATA / "raw" / "Run #901"), str(DATA / "raw" / "Run #902"), "--out", str(tmp_path), "--mock",
          "--edc", str(DATA / "edc"), "--qc-ranges", str(DATA / "reference" / "qc_ranges.csv"),
          "--answer-key", str(DATA / "answer_key"), "--grade", str(DATA / "answer_key")])
    g = json.loads((tmp_path / "grade.json").read_text(encoding="utf-8"))
    total = g["cells"]["answer key cells"]
    assert g["cells"]["decisions correct (incl. acceptable alternatives)"] == f"{total} / {total}"
    assert g["cells"]["wrong values extracted"] == 0
    found, seeded = g["edc"]["seeded discrepancies found"].split(" / ")
    assert found == seeded
    assert g["edc"]["findings that are not seeded (false alarms)"] == 0
    assert g["qc"]["out-of-range QC results flagged"] == 1
    assert g["purity"]["mixed plates found"] == "2 / 2"
    found, planted = g["plates"]["planted plate artifacts found"].split(" / ")
    assert found == planted
    assert g["plates"]["artifact calls not planted (false alarms)"] == 0
    assert g["plates"]["plate-vs-worksheet disagreements"] == 0
    assert (tmp_path / "plates.html").exists()


def test_legal_values_and_normalization():
    assert R.legal_values("DEMO-GN-A", "MEM") == ["<=0.015", "0.03", "0.06", "0.12", "0.25", "0.5", "1", "2", ">2"]
    assert R.normalize_value(" ≤ 0.25") == "<=0.25"
    assert R.normalize_value("=<1") == "<=1"
    assert R.drug_code("DEMO-GN-A", "Pip Tazo") == "TZP"
    assert R.drug_code("DEMO-GN-B", "Ceftolozane-tazobactam") == "C/T"


def _page(status="Approved", value="0.5", dns=False, legibility="clear", note=""):
    res = {"drug_label": "Ceftazidime", "position": 4, "value": value, "interp": "S", "do_not_send": dns,
           "entry": "handwritten", "struck_value": "", "legibility": legibility, "note": note}
    st = {"position": 4, "status": status, "status_note": "", "recorded_by": "x"}
    return {"worksheets": {"Run 1 worksheets 01jan2026.pdf": [
        {"page": 1, "page_type": "susceptibility", "isolate_no": "1", "sheet_date": "", "run_number": 1,
         "isolate_comment": "", "panels": [{"panel": "DEMO-GN-A", "statuses": [st], "results": [res]}]}]}}


def test_decision_gates():
    action = lambda **kw: R.decide_cells(_page(**kw))[0]["action"]  # noqa: E731
    assert action() == "extract"
    assert action(status="Repeat") == "exclude"
    assert action(dns=True) == "exclude"
    assert action(status="unclear") == "review"
    assert action(value="7") == "review"                 # not a two-fold dilution
    assert action(value="<0.25") == "review"             # bare '<' is not a legal result
    assert action(legibility="uncertain") == "review"
    assert action(status="Repeat", value="7") == "exclude"   # a clear status wins over a bad value


def test_newest_file_wins():
    old = _page()
    new = _page(value="1")
    pages = new["worksheets"].pop("Run 1 worksheets 01jan2026.pdf")
    old["worksheets"]["Run 1 update 05jan2026.pdf"] = pages
    cells = {c["file"]: c for c in R.decide_cells(old)}
    assert cells["Run 1 worksheets 01jan2026.pdf"]["action"] == "superseded"
    assert cells["Run 1 update 05jan2026.pdf"]["action"] == "extract"


def test_edc_classification():
    rows = [dict(run=1, position=4, panel="DEMO-GN-A", testcode=c, value=v, action="extract", reason="")
            for c, v in [("CAZ", ">32"), ("CRO", "0.5"), ("FEP", "1"), ("MEM", "0.12")]]
    edc = [dict(RUNNUMBER="1", RUNPOSITION="4", PANELNAME="DEMO-GN-A", TESTCODE=c, TESTRSLT=v)
           for c, v in [("CAZ", "32"), ("CRO", "1"), ("FEP", "0.12"), ("MEM", "1")]]
    kinds = {f["testcode"]: f["finding"] for f in R.edc_findings(rows, edc)}
    assert kinds == {"CAZ": "qualifier_dropped", "CRO": "one_dilution_off", "FEP": "drug_swap", "MEM": "drug_swap"}


class _FakeStream:
    def __init__(self, sink, kwargs):
        sink.append(kwargs)
        text = json.dumps({"page_type": "other", "isolate_no": "", "sheet_date": "", "run_number": 0,
                           "isolate_comment": "", "panels": []})
        self.msg = SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=text)],
                                   usage=SimpleNamespace(input_tokens=10, output_tokens=5))

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get_final_message(self):
        return self.msg


def test_request_shape_and_cache(tmp_path, monkeypatch):
    calls = []
    reader = X.ClaudeReader.__new__(X.ClaudeReader)
    reader.client = SimpleNamespace(messages=SimpleNamespace(stream=lambda **kw: _FakeStream(calls, kw)))
    reader.cache, reader.effort, reader.replay = tmp_path, "medium", False
    reader.usage, reader.served = {"input_tokens": 0, "output_tokens": 0}, {"saved": 0, "api": 0}
    out = reader.worksheet_page(b"\x89PNG fake")
    reader.worksheet_page(b"\x89PNG fake")                  # second call is served from the cache
    assert out["page_type"] == "other" and len(calls) == 1
    assert reader.served == {"saved": 1, "api": 1}
    kw = calls[0]
    assert kw["model"] == "claude-opus-5-5"
    assert kw["output_config"]["format"] == {"type": "json_schema", "schema": WORKSHEET_SCHEMA}
    assert kw["messages"][0]["content"][0]["source"]["media_type"] == "image/png"

    # replay: the saved response is served with no key and no client; an unseen image fails clearly
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    replay = X.ClaudeReader(tmp_path, "medium", replay=True)
    assert replay.client is None
    assert replay.worksheet_page(b"\x89PNG fake") == out
    with pytest.raises(SystemExit, match="no saved response"):
        replay.worksheet_page(b"\x89PNG other")


def test_missing_key_message(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    with pytest.raises(SystemExit, match="--replay"):
        X.ClaudeReader(tmp_path)


def test_env_file(tmp_path, monkeypatch):
    from cwqc.env import find_env, load_env
    (tmp_path / ".env").write_text('# comment\nexport CWQC_T1="quoted value"\nCWQC_T2=plain  # note\n'
                                   "CWQC_T3=from file\n", encoding="utf-8")
    sub = tmp_path / "a" / "b"
    sub.mkdir(parents=True)
    monkeypatch.setenv("CWQC_T3", "from shell")
    for k in ("CWQC_T1", "CWQC_T2"):
        monkeypatch.delenv(k, raising=False)
    assert find_env(sub) == tmp_path / ".env"           # found from a subfolder
    load_env(find_env(sub))
    assert os.environ["CWQC_T1"] == "quoted value"
    assert os.environ["CWQC_T2"] == "plain"
    assert os.environ["CWQC_T3"] == "from shell"        # the shell wins over .env


def _plate(name):
    import cv2
    from cwqc.susceptibility import plates as P
    hits = [p for p in (DATA / "raw" / "Run #901").glob("*.jpg") if name in p.name]
    return P, cv2.imread(str(hits[0]), cv2.IMREAD_GRAYSCALE)


def test_plate_found_and_reads_match_worksheet():
    from cwqc.susceptibility import vocab as V
    P, gray = _plate("Pos001 Panel DEMO-GN-A")
    plate = P.find_plate(gray)
    assert plate is not None and abs(plate[2]) < 2
    calls, weak = P.classify(P.score_wells(gray, plate), range(len(V.PANELS["DEMO-GN-A"])))
    assert not weak and calls[(0, 11)] == "clear" and calls[(1, 11)] == "growth"
    k, issues = P.check_column(calls, 0, R.offset("DEMO-GN-A", "AMK", "16"))   # AMK is 16 on the sheet
    assert not [i for i in issues if i[0] == "plate_disagrees"]
    k2, issues2 = P.check_column(calls, 0, k + 1)                              # one dilution off
    assert ("plate_disagrees", min(k, 7)) in issues2


def test_weak_growth_control_is_flagged():
    from cwqc.susceptibility import vocab as V
    P, gray = _plate("Pos005 Panel DEMO-GN-A")          # planted weak growth control
    plate = P.find_plate(gray)
    _, weak = P.classify(P.score_wells(gray, plate), range(len(V.PANELS["DEMO-GN-A"])))
    assert weak
