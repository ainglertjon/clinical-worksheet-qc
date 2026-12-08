"""Cross-checks: same value, order, allowed pairs; judged per subject on worksheet readings."""
import json

from cwqc import crosscheck as C
from cwqc.review import Row

SAME = {"rel": "same"}
BEFORE = {"rel": "before"}
GRAM_VS_CULTURE = {"rel": "map", "table": [{"a": "1+", "b": ["Rare", "Few"]}, {"a": "4+", "b": ["Moderate", "Heavy"]},
                                           {"a": "N/A", "b": ["No growth", "(blank)"]}]}


def test_same():
    assert C.judge(SAME, "ETA", "eta", "choice")[0] == "PASS"
    assert C.judge(SAME, "ETA", "BAL", "choice") == ("FAIL", "ETA vs BAL")
    assert C.judge(SAME, None, "", "choice")[0] == "UNCHECKED"


def test_before_dates_times_numbers():
    assert C.judge(BEFORE, "10:05", "12:40")[0] == "PASS"
    assert C.judge(BEFORE, "11:51", "11:10") == ("FAIL", "11:51 is after 11:10")   # plated before prep started
    assert C.judge(BEFORE, "2026-11-02", "03-Nov-2026")[0] == "PASS"
    assert C.judge(BEFORE, "10:05", "2026-11-02")[0] == "UNCHECKED"


def test_allowed_pairs_table():
    assert C.judge(GRAM_VS_CULTURE, "1+", "Few", "choice", "choice")[0] == "PASS"
    assert C.judge(GRAM_VS_CULTURE, "4+", "Rare", "choice", "choice")[0] == "FAIL"
    assert C.judge(GRAM_VS_CULTURE, "N/A", None, "choice", "choice")[0] == "PASS"
    assert C.judge(GRAM_VS_CULTURE, "2+", "Rare", "choice", "choice")[0] == "UNCHECKED"
    star = {"rel": "map", "table": [{"a": "No", "b": ["(blank)"]}, {"a": "*", "b": ["(filled)"]}]}
    assert C.judge(star, "Yes", "GNR")[0] == "PASS" and C.judge(star, "No", "GNR")[0] == "FAIL"


def row(sample, form, field, value, conf=0.95):
    return Row(sample, form, field, field, value, None, None, conf, "MATCH", "")


def test_evaluate_per_subject_across_forms(tmp_path):
    checks = [{"name": "workflow", "a": {"form": "G", "field": "wf"}, "rel": "same", "b": {"form": "A", "field": "wf"}}]
    rows = [row("S1", "G", "wf", "ETA"), row("S1", "A", "wf", "BAL"),
            row("S2", "G", "wf", "BAL"), row("S2", "A", "wf", "BAL"),
            row("S3", "G", "wf", "ETA"),
            row("S4", "G", "wf", "ETA", 0.5), row("S4", "A", "wf", "ETA")]
    got = {r.subject: r.status for r in C.evaluate(checks, rows)}
    assert got == {"S1": "FAIL", "S2": "PASS", "S3": "UNCHECKED", "S4": "UNCHECKED"}


def test_load_page_setup(tmp_path):
    p = tmp_path / "setup.json"
    p.write_text(json.dumps({"version": 2, "forms": [{"uid": "w1", "name": "GRAM"}, {"uid": "w2", "name": "ASSAY"}],
                             "checks": [{"name": "x", "a": {"f": "w1", "field": "wf"}, "rel": "same", "b": {"f": "w2", "field": "wf"}}]}))
    c = C.load(p)[0]
    assert c["a"] == {"form": "GRAM", "field": "wf"} and c["b"] == {"form": "ASSAY", "field": "wf"}
