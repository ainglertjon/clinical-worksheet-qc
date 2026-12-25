"""Offline tests: no API key needed. A fake client stands in for Anthropic."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "evals"))

from cwqc import extract as X  # noqa: E402
from cwqc.cli import process  # noqa: E402
from cwqc.compare import compare, load_edc, normalize  # noqa: E402
from cwqc.qc_rules import FLAG, run_rules  # noqa: E402
from cwqc.schema import TOOL_NAME, build_tool, field_names  # noqa: E402

DATA = ROOT / "data" / "synthetic"


def truth(sid):
    return json.loads((DATA / sid / "ground_truth.json").read_text())


def mock_forms(sid):
    gt = truth(sid)
    return {ws: X.mock_extract(gt, sid, ws) for ws in gt["forms"]}


class FakeClient:
    """Returns a tool_use response built from ground truth, with one field degraded."""

    def __init__(self, gt, low_conf_field=None):
        self.gt, self.low = gt, low_conf_field
        self.calls = []
        self.messages = self

    def create(self, **params):
        self.calls.append(params)
        text = next(b["text"] for b in params["messages"][0]["content"] if b["type"] == "text")
        ws = text.split(":")[1].split(".")[0].split(" (")[0].strip()
        fields = self.gt["forms"][ws]["fields"]
        data = {n: {"value": v, "confidence": 0.95, "evidence": "fake"} for n, v in fields.items()}
        if self.low in data:
            data[self.low]["confidence"] = 0.4
        block = SimpleNamespace(type="tool_use", name=TOOL_NAME, input=data)
        usage = SimpleNamespace(input_tokens=1500, output_tokens=600,
                                cache_read_input_tokens=1200, cache_creation_input_tokens=0)
        return SimpleNamespace(content=[block], usage=usage)


# ------------------------------------------------------------------ schema

def test_tool_has_value_confidence_evidence_for_every_field():
    tool = build_tool("gram_stain")
    props = tool["input_schema"]["properties"]
    assert list(props) == field_names("gram_stain") and len(props) == 16
    assert all(p["required"] == ["value", "confidence", "evidence"] for p in props.values())
    assert len(build_tool("assay_run")["input_schema"]["properties"]) == 15


def test_request_uses_auto_tool_choice_and_caches_prefix():
    req = X.build_request(b"\x89PNG fake", "assay_run")
    # Sonnet 5.5 / Opus 5.5 reject forced tool_choice; auto + explicit instruction instead
    assert req["tool_choice"] == {"type": "auto"}
    assert "strict" not in req["tools"][0]
    assert TOOL_NAME in req["messages"][0]["content"][1]["text"]
    assert req["system"][0]["cache_control"]["type"] == "ephemeral"
    assert req["tools"][0]["cache_control"]["type"] == "ephemeral"
    assert req["messages"][0]["content"][0]["type"] == "image"


# ------------------------------------------------------------------ extraction

def test_extract_with_fake_client_parses_and_flags_low_confidence():
    gt = truth("DEMO-0001")
    client = FakeClient(gt, low_conf_field="wbc")
    ex = X.extract(DATA / "DEMO-0001" / "gram_stain.pdf", "DEMO-0001", "gram_stain", client=client)
    assert ex.values()["org1_morphology"] == "GNR"
    assert ex.review_fields() == ["wbc"]
    assert ex.usage["cache_read_input_tokens"] == 1200
    assert len(client.calls) == 1


def test_missing_field_in_model_output_is_unread_not_blank():
    msg = SimpleNamespace(content=[SimpleNamespace(type="tool_use", name=TOOL_NAME,
                                                   input={"specimen_id": {"value": "X", "confidence": 0.9, "evidence": ""}})])
    ex = X.parse_response(msg, "X", "gram_stain")
    assert ex.fields["wbc"].confidence == 0.0 and ex.fields["wbc"].needs_review


def test_no_tool_call_is_retried_once():
    gt = truth("DEMO-0001")
    good = FakeClient(gt)
    calls = []

    class Flaky:
        messages = None

        def create(self, **params):
            calls.append(1)
            if len(calls) == 1:
                return SimpleNamespace(content=[SimpleNamespace(type="text", text="Here are the fields...")])
            return good.create(**params)

    c = Flaky()
    c.messages = c
    ex = X.extract(DATA / "DEMO-0001" / "gram_stain.pdf", "DEMO-0001", "gram_stain", client=c)
    assert len(calls) == 2 and ex.values()["wbc"] == "3+"


def test_malformed_field_goes_to_review():
    msg = SimpleNamespace(content=[SimpleNamespace(type="tool_use", name=TOOL_NAME,
                                                   input={"wbc": "3+", "specimen_id": {"value": 7, "confidence": "0.9"}})])
    ex = X.parse_response(msg, "X", "gram_stain")
    assert ex.fields["wbc"].needs_review and ex.fields["specimen_id"].value == "7"


def test_response_without_tool_call_raises():
    with pytest.raises(ValueError):
        X.parse_response(SimpleNamespace(content=[SimpleNamespace(type="text", text="hi")]), "X", "gram_stain")


# ------------------------------------------------------------------ normalization

@pytest.mark.parametrize("raw,ftype,expected", [
    ("04Nov2026", "date", "2026-11-04"),
    ("12/4/26", "date", "2026-12-04"),
    ("4-Dec-26", "date", "2026-12-04"),
    ("2:30pm", "time", "14:30"),
    ("1450", "time", "14:50"),
    ("4:05 pm", "time", "16:05"),
    ("n/a", "text", "N/A"),
    ("None: 0", "choice", "none"),
    ("k.m.", "initials", "KM"),
    ("", "text", None),
])
def test_normalize(raw, ftype, expected):
    assert normalize(raw, ftype) == expected


# ------------------------------------------------------------------ comparison

def test_clean_specimen_matches_edc():
    edc = load_edc(DATA / "edc_export.csv")
    for ex in mock_forms("DEMO-0001").values():
        assert {c.status for c in compare(ex, edc)} == {"MATCH"}


def test_discrepancies_found_in_demo_0003():
    edc = load_edc(DATA / "edc_export.csv")
    disc = [(ws, c.field) for ws, ex in mock_forms("DEMO-0003").items()
            for c in compare(ex, edc) if c.status == "DISCREPANCY"]
    assert sorted(disc) == [("assay_run", "dilution"), ("assay_run", "time_plated"), ("gram_stain", "wbc")]


def test_messy_formats_still_match_edc():
    """DEMO-0007 values written as 12/4/26, 2:30pm, 1450, n/a must not be discrepancies."""
    edc = load_edc(DATA / "edc_export.csv")
    gt = truth("DEMO-0007")
    messy = {"slide_prep_date": "12/4/26", "slide_prep_time": "2:30pm", "slide_prep_initials": "k.m.", "comments": "n/a"}
    ex = X.mock_extract(gt, "DEMO-0007", "gram_stain")
    for k, v in messy.items():
        ex.fields[k].value = v
    assert all(c.status == "MATCH" for c in compare(ex, edc))


def test_ambiguous_marks_go_to_review():
    edc = load_edc(DATA / "edc_export.csv")
    statuses = {c.field: c.status for ex in mock_forms("DEMO-0005").values() for c in compare(ex, edc)}
    assert statuses["squamous_cells"] == "REVIEW" and statuses["flow_through_gt_7ml"] == "REVIEW"


# ------------------------------------------------------------------ QC rules

@pytest.mark.parametrize("sid", ["DEMO-0001", "DEMO-0002", "DEMO-0003", "DEMO-0004", "DEMO-0005", "DEMO-0006", "DEMO-0007"])
def test_qc_flags_match_expected(sid):
    forms = {ws: ex.values() for ws, ex in mock_forms(sid).items()}
    flags = sorted(r.rule_id for r in run_rules(forms) if r.status == FLAG)
    assert flags == sorted(truth(sid)["expect_flags"])


def test_plating_window_detail():
    forms = {ws: ex.values() for ws, ex in mock_forms("DEMO-0002").items()}
    ar04 = next(r for r in run_rules(forms) if r.rule_id == "AR-04")
    assert ar04.status == FLAG and "291 min" in ar04.detail


# ------------------------------------------------------------------ report + eval

def test_report_has_four_sheets(tmp_path):
    edc = load_edc(DATA / "edc_export.csv")
    res = process(DATA / "DEMO-0002", edc, tmp_path, mock=True)
    wb = load_workbook(res["report"])
    assert wb.sheetnames == ["Summary", "Extraction", "Field Comparison", "QC Checks"]
    assert len(res["qc_flags"]) == 6


def test_eval_scores_and_calibration():
    import run_eval

    gt = run_eval.load_truth(DATA)
    exs = {(sid, ws): X.mock_extract(gt[sid], sid, ws) for sid in gt for ws in gt[sid]["forms"]}
    # inject one confident error and one flagged error
    exs[("DEMO-0004", "gram_stain")].fields["wbc"].value = "2+"
    exs[("DEMO-0006", "gram_stain")].fields["workflow_type"].value = "ETA"
    exs[("DEMO-0006", "gram_stain")].fields["workflow_type"].confidence = 0.5
    res = run_eval.score(gt, exs)
    cal = res["calibration"]
    assert cal["wrong_fields"] == 2 and cal["caught_errors_pct"] == 50.0
    assert cal["ambiguous_fields"] == 2 and cal["flagged_ambiguous_pct"] == 100.0
    assert res["accuracy"]["overall"]["total"] == 7 * 31 - 2


def test_one_failed_specimen_does_not_stop_the_others(tmp_path, monkeypatch, capsys):
    from cwqc import cli

    real = X.mock_extract

    def flaky(gt, sid, ws):
        if sid == "DEMO-0002":
            raise ValueError("Response contained no worksheet tool call")
        return real(gt, sid, ws)

    monkeypatch.setattr(X, "mock_extract", flaky)
    (tmp_path / "DEMO-0002_QC.xlsx").write_text("earlier run")
    with pytest.raises(SystemExit, match="1 of 7 specimens FAILED: DEMO-0002"):
        cli.main(["--mock", "--out", str(tmp_path)])
    assert "DEMO-0002: FAILED, no report written" in capsys.readouterr().err
    assert (tmp_path / "DEMO-0007_QC.xlsx").exists() and not (tmp_path / "DEMO-0002_QC.xlsx").exists()
    assert (tmp_path / "DEMO-0002_QC_previous.xlsx").read_text() == "earlier run"
