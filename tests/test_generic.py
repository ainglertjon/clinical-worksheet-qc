"""Offline tests for the generic reviewer (no API key). A fake client stands in for Claude."""
import contextlib
import csv
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace as N

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cwqc import export as E, mapping as M, review as R, schema as S, template as T  # noqa: E402

PDF = ROOT / "data" / "synthetic" / "blank" / "gram_stain.pdf"  # any PDF works as a stand-in image


@pytest.fixture(autouse=True)
def tmp_library(tmp_path, monkeypatch):
    lib = tmp_path / "library"
    monkeypatch.setattr(S, "LIBRARY", lib)
    monkeypatch.setattr(M, "MAPS", lib / "maps")
    S.load_schema.cache_clear()
    yield lib
    S.load_schema.cache_clear()


class Fake:
    def __init__(self, tool, payload):
        self.tool, self.payload, self.messages = tool, payload, self

    stop_reason = "tool_use"

    def create(self, **kw):
        return N(content=[N(type="tool_use", name=self.tool, input=self.payload)], usage=None,
                 stop_reason=self.stop_reason)

    @contextlib.contextmanager
    def stream(self, **kw):
        yield N(get_final_message=lambda: self.create(**kw))


PROPOSAL = {"title": "Demo Worksheet", "fields": [
    {"name": "Specimen ID", "label": "Specimen No.", "type": "text", "page": 1},
    {"name": "start_date", "label": "Start date", "type": "date", "page": 1},
    {"name": "reader", "label": "Reader initials", "type": "initials", "page": 1},
    {"name": "growth", "label": "Growth on plates", "type": "choice", "options": ["Yes", "No"], "mark": "check", "page": 1},
    {"name": "growth", "label": "duplicate", "type": "checkbox", "page": 1},
    {"name": "count", "label": "Colony count", "type": "weird", "page": 9},
    {"name": "lonely", "label": "One option only", "type": "choice", "options": ["A"], "page": 1},
]}


def make_form():
    form, warnings = T.propose(PDF, client=Fake(T.TOOL, PROPOSAL))
    T.confirm("DEMO", form)
    return form, warnings


def test_template_cleans_and_saves(tmp_library):
    form, warnings = make_form()
    names = [f["name"] for f in form["fields"]]
    assert names == ["specimen_id", "start_date", "reader", "growth", "growth_2", "count", "lonely"]
    types = {f["name"]: f["type"] for f in form["fields"]}
    assert types["count"] == "text" and types["lonely"] == "text"
    assert form["fields"][5]["page"] == 1  # out-of-range page fixed
    assert any("duplicate" in w for w in warnings)
    assert "DEMO" in S.load_schema()
    assert (tmp_library / "DEMO.json").exists()


def write_wide_xlsx(path):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Micro"
    ws.append(["Subject ID", "Start Date", "Reader Initials", "Growth on Plates", "Colony Count", "Site"])
    ws.append(["DEMO-0001", "17MAY2026", "km", "Y", "109", "X"])
    ws.append(["DEMO-0002", "24MAY2026", "KM", "N", ">200", "X"])
    wb.save(path)


def test_export_wide_and_long(tmp_path):
    x = tmp_path / "e.xlsx"
    write_wide_xlsx(x)
    ex = E.load(x)
    assert ex.forms() == ["Micro"] and ex.subjects() == ["demo0001", "demo0002"]
    assert ex.records[("demo0001", "Micro")]["Colony Count"] == "109"
    c = tmp_path / "long.csv"
    with open(c, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["Subject", "Form", "Item", "Value"])
        w.writerow(["DEMO-0001", "Micro", "COUNT", "12"])
    ex2 = E.load(c)
    assert ex2.records[("demo0001", "Micro")] == {"COUNT": "12"}


def test_offline_mapping_and_review(tmp_path):
    make_form()
    x = tmp_path / "e.xlsx"
    write_wide_xlsx(x)
    ex = E.load(x)
    maps = M.guess("DEMO", "Micro", ex)
    got = {m["field"]: m["column"] for m in maps}
    assert got["start_date"] == "Start Date" and got["reader"] == "Reader Initials"
    assert got["growth"] == "Growth on Plates"
    M.save("DEMO", "Micro", maps, ex.subject_column["Micro"])
    vals = {"specimen_id": "DEMO-0001", "start_date": "2026-05-17", "reader": "KM", "growth": "Yes", "count": "190"}
    rows = R.review_one(PDF, "DEMO", ex, subject="DEMO-0001", mock_values=vals)
    st = {r.field: r.status for r in rows}
    assert st["start_date"] == "MATCH" and st["reader"] == "MATCH" and st["growth"] == "MATCH"
    sc = R.score(rows)
    assert sc["compared"] >= 3
    out = R.write_workbook(rows, tmp_path / "review.xlsx")
    assert (tmp_path / "review.xlsx").exists() and out["score"] is not None


def test_model_mapping_is_cleaned(tmp_path):
    make_form()
    x = tmp_path / "e.xlsx"
    write_wide_xlsx(x)
    ex = E.load(x)
    payload = {"mappings": [
        {"field": "count", "column": "Colony Count", "confidence": 0.9},
        {"field": "reader", "column": "Colony Count", "confidence": 0.3},   # duplicate column, weaker
        {"field": "growth", "column": "No Such Column", "confidence": 0.9},  # unknown column
        {"field": "bogus", "column": "Site", "confidence": 0.9},             # unknown field
    ]}
    maps = M.propose("DEMO", "Micro", ex, client=Fake(M.TOOL, payload))
    got = {m["field"]: m["column"] for m in maps}
    assert got["count"] == "Colony Count" and got["reader"] is None and got["growth"] is None


@pytest.mark.parametrize("a,b,t,ok", [
    ("checked", "1", "checkbox", True), ("unchecked", "Y", "checkbox", False),
    ("Few: 3-10", "Few", "choice", True), ("2026-05-17", "17MAY2026", "date", True),
    ("109", ">200", "number", False), ("14:30", "2:30 pm", "time", True),
])
def test_same(a, b, t, ok):
    assert R.same(a, b, t) is ok


def test_printed_text_from_pdf_text_layer():
    text, source = T.printed_text(ROOT / "data" / "synthetic" / "blank" / "gram_stain.pdf", ocr=False)
    assert source == "the PDF text"
    assert "p1 (" in text and "Specimen ID" in text and "White blood cells" in text


def test_blank_required_entry_is_missing_even_without_export_column(tmp_path, monkeypatch):
    monkeypatch.setattr(S, "LIBRARY", tmp_path)
    monkeypatch.setattr(M, "MAPS", tmp_path / "maps")
    S.load_schema.cache_clear()
    S.save_form("MISS", {"title": "t", "pages": 1, "fields": [
        {"name": "specimen_id", "label": "ID", "type": "text", "page": 1},
        {"name": "reader", "label": "Read by", "type": "initials", "page": 1},           # not in export
        {"name": "count", "label": "Count", "type": "number", "page": 1},                # in export
        {"name": "comments", "label": "Comments", "type": "text", "page": 1},            # optional
        {"name": "tech", "label": "Tech", "type": "initials", "page": 1, "required": False}]})
    x = tmp_path / "e.csv"
    x.write_text("Subject,Count\nDEMO-0001,12\n")
    ex = E.load(x)
    M.save("MISS", ex.forms()[0], [{"field": "count", "column": "Count"}], "Subject")
    rows = R.review_one(None, "MISS", ex, subject="DEMO-0001",
                        mock_values={"specimen_id": "DEMO-0001", "reader": None, "count": None, "comments": None, "tech": ""})
    st = {r.field: r.status for r in rows}
    assert st["reader"] == "MISSING" and st["count"] == "MISSING"
    assert st["comments"] == "NOT_IN_EDC" and st["tech"] == "NOT_IN_EDC"
    sc = R.score(rows)
    assert sc["missing"] == 2 and sc["compared"] == 1 and sc["match"] == 0
    S.load_schema.cache_clear()


def _na_form(tmp_path, monkeypatch, fields):
    monkeypatch.setattr(S, "LIBRARY", tmp_path)
    monkeypatch.setattr(M, "MAPS", tmp_path / "maps")
    S.load_schema.cache_clear()
    S.save_form("NA", {"title": "t", "pages": 1, "fields": fields})
    x = tmp_path / "e.csv"
    x.write_text("Subject,Comments\nDEMO-0001,plate re-read\n")
    ex = E.load(x)
    M.save("NA", ex.forms()[0], [{"field": "comments", "column": "Comments"}], "Subject")
    return ex


NA_FIELDS = [
    {"name": "specimen_id", "label": "ID", "type": "text", "page": 1},
    {"name": "row_1_morphology", "label": "Morphology", "type": "text", "page": 1, "na": "morphology_na"},
    {"name": "morphology_na", "label": "N/A", "type": "checkbox", "page": 1},
    {"name": "comments", "label": "Comments", "type": "text", "page": 1},
    {"name": "comments_na", "label": "N/A", "type": "checkbox", "page": 1},
    {"name": "notes", "label": "Notes", "type": "text", "page": 1},
]
# The linking rule itself is tested against the web page's in tests/test_web_rules.py.


def test_na_rows_without_export_record_are_not_compared(tmp_path, monkeypatch):
    ex = _na_form(tmp_path, monkeypatch, NA_FIELDS)
    rows = R.review_one(None, "NA", ex, subject="DEMO-0009",  # not in the export
                        mock_values={"specimen_id": "DEMO-0009", "comments": None, "comments_na": "unchecked"})
    st = {r.field: r.status for r in rows}
    assert st["comments"] == "MISSING"
    assert R.score(rows)["compared"] == 0
    S.load_schema.cache_clear()


@pytest.mark.parametrize("vals,want", [
    ({"row_1_morphology": None, "morphology_na": "checked"}, {"row_1_morphology": "NOT_IN_EDC"}),
    ({"row_1_morphology": None, "morphology_na": "unchecked"}, {"row_1_morphology": "MISSING"}),
    ({"row_1_morphology": "GPC", "morphology_na": "checked"}, {"row_1_morphology": "REVIEW"}),
    ({"comments": None, "comments_na": "unchecked"}, {"comments": "MISSING"}),
    ({"comments": None, "comments_na": "checked"}, {"comments": "MISMATCH"}),  # export has a comment
    ({"notes": None}, {"notes": "NOT_IN_EDC"}),                               # no N/A box: optional stays optional
])
def test_na_box_decides_whether_a_blank_is_answered(tmp_path, monkeypatch, vals, want):
    ex = _na_form(tmp_path, monkeypatch, NA_FIELDS)
    base = {"specimen_id": "DEMO-0001", "row_1_morphology": "GPC", "morphology_na": "unchecked",
            "comments": "plate re-read", "comments_na": "unchecked", "notes": None}
    rows = R.review_one(None, "NA", ex, subject="DEMO-0001", mock_values={**base, **vals})
    st = {r.field: r.status for r in rows}
    assert {k: st[k] for k in want} == want
    S.load_schema.cache_clear()


def test_template_keeps_valid_na_links_only():
    form, warnings = T.clean({"title": "t", "fields": [
        {"name": "specimen_id", "label": "ID", "type": "text", "page": 1},
        {"name": "comments", "label": "Comments", "type": "text", "page": 1, "na": "Comments NA"},
        {"name": "comments_na", "label": "N/A", "type": "checkbox", "page": 1},
        {"name": "wbc", "label": "WBC", "type": "text", "page": 1, "na": "missing_box"}]}, pages=1)
    by = {f["name"]: f for f in form["fields"]}
    assert by["comments"]["na"] == "comments_na" and "na" not in by["wbc"]
    assert any("missing_box" in w for w in warnings)


def test_template_drops_an_na_link_to_a_utc_box():
    form, warnings = T.clean({"title": "t", "fields": [
        {"name": "specimen_id", "label": "ID", "type": "text", "page": 1},
        {"name": "row_1_count_1ul", "label": "Count, 1 µL", "type": "number", "page": 1, "na": "row_1_count_1ul_na"},
        {"name": "row_1_count_1ul_na", "label": "UTC", "type": "checkbox", "page": 1}]}, pages=1)
    assert "na" not in {f["name"]: f for f in form["fields"]}["row_1_count_1ul"]
    assert any("UTC" in w for w in warnings)


def test_ticked_row_na_box_answers_entries_with_their_own_box(tmp_path, monkeypatch):
    fields = [{"name": "specimen_id", "label": "ID", "type": "text", "page": 1},
              {"name": "comments", "label": "Comments", "type": "text", "page": 1},
              {"name": "row_3_count", "label": "Count", "type": "number", "page": 1},
              {"name": "row_3_bin", "label": "Bin", "type": "text", "page": 1, "na": "row_3_bin_na"},
              {"name": "row_3_bin_na", "label": "N/A", "type": "checkbox", "page": 1},
              {"name": "row_3_isolate_na", "label": "Isolate C N/A", "type": "checkbox", "page": 1}]
    ex = _na_form(tmp_path, monkeypatch, fields)
    base = {"specimen_id": "DEMO-0001", "comments": "plate re-read", "row_3_count": None, "row_3_bin": None,
            "row_3_bin_na": "unchecked"}
    st = {r.field: r.status for r in R.review_one(None, "NA", ex, subject="DEMO-0001",
                                                  mock_values={**base, "row_3_isolate_na": "checked"})}
    assert st["row_3_count"] == "NOT_IN_EDC" and st["row_3_bin"] == "NOT_IN_EDC"
    st = {r.field: r.status for r in R.review_one(None, "NA", ex, subject="DEMO-0001",
                                                  mock_values={**base, "row_3_isolate_na": "unchecked"})}
    assert st["row_3_count"] == "MISSING" and st["row_3_bin"] == "MISSING"
    S.load_schema.cache_clear()


def test_unused_table_row_is_not_missing(tmp_path, monkeypatch):
    fields = [{"name": "specimen_id", "label": "ID", "type": "text", "page": 1}] + [
        {"name": f"iso_{r}_{c}", "label": f"Isolate {r} {c}", "type": "text", "page": 1}
        for r in "ab" for c in ("org", "count")]
    ex = _na_form(tmp_path, monkeypatch, fields)
    rows = R.review_one(None, "NA", ex, subject="DEMO-0001", mock_values={
        "specimen_id": "DEMO-0001", "iso_a_org": "KPNE", "iso_a_count": None, "iso_b_org": None, "iso_b_count": None})
    st = {r.field: r.status for r in rows}
    assert st["iso_a_count"] == "MISSING"                                   # row A is used
    assert st["iso_b_org"] == "NOT_IN_EDC" and st["iso_b_count"] == "NOT_IN_EDC"
    assert next(r for r in rows if r.field == "iso_b_org").evidence.startswith("unused table row")
    S.load_schema.cache_clear()


def test_unsure_blank_goes_to_review_even_without_export_column(tmp_path, monkeypatch):
    from cwqc import extract as X
    ex = _na_form(tmp_path, monkeypatch, [{"name": "specimen_id", "label": "ID", "type": "text", "page": 1},
                                          {"name": "reader", "label": "Reader", "type": "initials", "page": 1},
                                          {"name": "notes", "label": "Notes", "type": "text", "page": 1}])
    real = X.FieldReading  # the mock reads everything at 0.95; make its blanks unsure
    monkeypatch.setattr(X, "FieldReading", lambda v, c, ev="": real(v, 0.5 if ev == "mock" and v is None else c, ev))
    rows = R.review_one(None, "NA", ex, subject="DEMO-0001",
                        mock_values={"specimen_id": "DEMO-0001", "reader": None, "notes": None})
    st = {r.field: r.status for r in rows}
    assert st["reader"] == "REVIEW" and st["notes"] == "NOT_IN_EDC"
    assert R.score(rows)["compared"] == 0
    S.load_schema.cache_clear()


def test_entry_missing_from_reading_and_compared_unsure_blank(tmp_path, monkeypatch):
    from cwqc import extract as X
    ex = _na_form(tmp_path, monkeypatch, [{"name": "specimen_id", "label": "ID", "type": "text", "page": 1},
                                          {"name": "reader", "label": "Reader", "type": "initials", "page": 1},
                                          {"name": "comments", "label": "Comments", "type": "text", "page": 1}])
    real = X.FieldReading
    monkeypatch.setattr(X, "FieldReading", lambda v, c, ev="": real(v, 0.5 if ev == "mock" and v is None else c, ev))
    rows = R.review_one(None, "NA", ex, subject="DEMO-0001", mock_values={"specimen_id": "DEMO-0001", "comments": None})
    by = {r.field: r for r in rows}
    assert by["reader"].status == "REVIEW" and by["reader"].evidence == "not read"   # left out of the reading
    assert by["comments"].status == "REVIEW" and by["comments"].edc == "plate re-read"  # in the export: compared
    assert R.score(rows)["compared"] == 1 and R.score(rows)["review"] == 1
    S.load_schema.cache_clear()


def test_close_id_goes_to_review_but_is_not_matched(tmp_path, monkeypatch):
    ex = _na_form(tmp_path, monkeypatch, NA_FIELDS)  # the export has DEMO-0001
    rows = R.review_one(None, "NA", ex, mock_values={"specimen_id": "DEMO-001", "row_1_morphology": "GPC",
                                                      "morphology_na": "unchecked", "comments": "plate re-read",
                                                      "comments_na": "unchecked"})
    by = {r.field: r for r in rows}
    assert by["specimen_id"].status == "REVIEW" and "demo0001" in by["specimen_id"].evidence
    assert by["comments"].status == "NO_RECORD" and R.score(rows)["compared"] == 0
    S.load_schema.cache_clear()


def test_blank_id_is_missing_and_not_matched_by_file_name(tmp_path, monkeypatch):
    ex = _na_form(tmp_path, monkeypatch, NA_FIELDS)
    rows = R.review_one("DEMO-0002.pdf", "NA", ex, mock_values={"specimen_id": None, "comments": "x"})
    by = {r.field: r for r in rows}
    assert by["specimen_id"].status == "MISSING" and by["comments"].status == "NO_RECORD"
    S.load_schema.cache_clear()


def test_cross_checks_group_one_subject_and_review_close_ids(tmp_path):
    from cwqc import crosscheck as C
    row = lambda sample, form, value: R.Row(sample, form, "specimen_id", "ID", value, None, None, 0.95, "NOT_IN_EDC", "")
    rows = [row("DEMO-0001", "GS", "DEMO-0001"), row("demo 0001", "AST", "DEMO-001")]
    check = [{"a": {"form": "GS", "field": "specimen_id"}, "rel": "same", "b": {"form": "AST", "field": "specimen_id"}}]
    res = C.evaluate(check, rows)
    assert [(c.subject, c.status) for c in res] == [("DEMO-0001", "REVIEW")]
    rows[1] = row("demo 0001", "AST", "DEMO-0002")                  # two characters apart: still fails
    rows[0] = row("DEMO-0001", "GS", "DEMO-0011")
    assert [c.status for c in C.evaluate(check, rows)] == ["FAIL"]
    R.write_workbook(rows, tmp_path / "r.xlsx", res)              # the workbook takes the new status


# ---------- one failure must not lose the rest
def test_a_field_list_request_is_one_the_sdk_accepts():
    """The SDK refuses a long request that is not streamed, before sending it. Checked with the real client."""
    import anthropic

    client = anthropic.Anthropic(api_key="sk-ant-test", base_url="http://127.0.0.1:9", max_retries=0)  # nothing listens
    with pytest.raises(anthropic.APIError):   # got as far as sending it; the refusal is a ValueError
        T.propose(PDF, client=client)


def test_a_cut_off_field_list_is_refused():
    fake = Fake(T.TOOL, PROPOSAL)
    fake.stop_reason = "max_tokens"
    with pytest.raises(ValueError, match="cut off"):
        T.propose(PDF, client=fake)


def run_review(tmp_path, monkeypatch, bad):
    """`review run` on three worksheets, those named in `bad` failing."""
    def fake(pdf, form_id, ex):
        if pdf in bad:
            raise ValueError("Response contained no worksheet tool call")
        return [R.Row(sample=pdf, form=form_id, field="wbc", label="WBC", worksheet="2+", edc="2+", column="WBC",
                      confidence=0.95, status="MATCH", evidence="")]

    monkeypatch.setattr(R, "review_one", fake)
    monkeypatch.setattr(R.E, "load", lambda *a: None)
    monkeypatch.setattr(R.M, "load", lambda form: {} if form == "G" else None)
    monkeypatch.chdir(tmp_path)
    for name in ("a.pdf", "b.pdf", "c.pdf"):
        (tmp_path / name).touch()
    out = tmp_path / "review.xlsx"
    return R.main(["run", "export.csv", "G=a.pdf", "G=b.pdf", "G=c.pdf", "--out", str(out)]), out


def test_one_unreadable_worksheet_keeps_the_others(tmp_path, monkeypatch, capsys):
    from openpyxl import load_workbook

    code, out = run_review(tmp_path, monkeypatch, {"b.pdf"})
    wb = load_workbook(out)
    assert code == 1 and "1 of 3 worksheets NOT READ" in capsys.readouterr().err
    assert [r[0].value for r in wb["Review"].iter_rows(min_row=2)] == ["a.pdf", "c.pdf"]
    notes = [r for r in wb["Summary"].iter_rows(values_only=True) if r[0] == "b.pdf"]
    assert len(notes) == 1 and "NOT READ" in notes[0][2]     # visible in the workbook, not only on screen


def test_no_workbook_when_nothing_could_be_read(tmp_path, monkeypatch):
    (tmp_path / "review.xlsx").write_text("earlier run")
    code, out = run_review(tmp_path, monkeypatch, {"a.pdf", "b.pdf", "c.pdf"})
    assert code == 1 and not out.exists()     # the earlier workbook can't be taken for this run's, and is kept
    assert (tmp_path / "review_previous.xlsx").read_text() == "earlier run"


@pytest.mark.parametrize("bad", ["NOMAP=b.pdf", "typo.pdf", "G=missing.pdf"])
def test_setup_mistakes_are_found_before_anything_is_read(tmp_path, monkeypatch, bad):
    run_review(tmp_path, monkeypatch, set())
    read = []
    monkeypatch.setattr(R, "review_one", lambda *a: read.append(a) or [])
    with pytest.raises(SystemExit):
        R.main(["run", "export.csv", "G=a.pdf", bad])
    assert read == []


def test_all_read_exits_clean(tmp_path, monkeypatch):
    code, out = run_review(tmp_path, monkeypatch, set())
    assert not code and out.exists()
