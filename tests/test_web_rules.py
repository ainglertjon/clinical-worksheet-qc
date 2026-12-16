"""The browser page's comparison rules (web/index.html), run under Node.

The page is one HTML file, so this test cuts out its "comparing" and "cross-checks"
sections (between the `// ---------- comparing` and `// ---------- results` markers) and
runs them with small stand-ins for the page helpers they use. Node is required; CI's
runner has it.
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PAGE = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
START, END = "// ---------- comparing", "// ---------- results"
STUBS = """
const normId=s=>String(s??'').toLowerCase().replace(/[^a-z0-9]/g,'');
const box=b=>Array.isArray(b)&&b.length===4?b:null;
const S={filled:[],checks:[],cross:[]};
"""


def run_js(body: str):
    """Run `body` after the page's comparing code; it must end by printing JSON."""
    node = shutil.which("node")
    if not node:
        pytest.fail("Node is needed to test the browser page's rules")
    a, b = PAGE.index(START), PAGE.index(END)
    script = STUBS + PAGE[a:b] + "\n" + body
    out = subprocess.run([node, "-"], input=script, capture_output=True, text=True, encoding="utf-8")
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def statuses(fields, read, cols=None, rec=None):
    """Status of each field (other than the subject) for one worksheet reading."""
    form = {"fields": fields, "subject": "specimen_id", "map": cols or {},
            "records": {"demo0001": {"_id": "DEMO-0001", **(rec or {})}} if rec is not None else {}}
    return run_js(f"""
const f={json.dumps(form)};f.records=new Map(Object.entries(f.records));
const q={{read:{json.dumps(read)},file:{{name:'scan.pdf'}}}};
console.log(JSON.stringify(Object.fromEntries(compare(q,f).map(r=>[r.field,[r.status,r.value,r.evidence]]))))""")


F = lambda name, type="text", **k: {"name": name, "label": name, "type": type, "options": [], "page": 1,
                                    "required": type != "checkbox", **k}
R = lambda value, confidence=0.95: {"value": value, "confidence": confidence}


NA_LINK_FIELDS = [
    F("specimen_id"), F("row_1_morphology", na="morphology_na"), F("row_2_morphology"), F("morphology_na", "checkbox"),
    F("comments", required=False), F("comments_na", "checkbox"),
    F("gs_comments", required=False), F("gs_comments_na", "checkbox"),       # exact name beats a looser match
    F("time"), F("collection_time"), F("time_read"), F("time_na", "checkbox"),  # time_na is only time's box
    F("row_3_qty"), F("row_3_org"), F("row_3_na", "checkbox"),                  # a row's N/A box covers the row
    F("wbc", na="nope"), F("rbc", na="wbc_box"), F("wbc_box", "checkbox"),
    F("squames", na="-"), F("squames_na", "checkbox"),                          # "-" turns the auto link off
    F("flag", "checkbox", na="wbc_box"),                                        # a checkbox never has an N/A box
    F("org_gram"), F("org_gram_stain"), F("org_gram_na", "checkbox"),          # org_gram is not a row id (one letter or number)
]
NA_LINKS = {"row_1_morphology": "morphology_na", "comments": "comments_na", "gs_comments": "gs_comments_na",
            "time": "time_na", "row_3_qty": "row_3_na", "row_3_org": "row_3_na", "rbc": "wbc_box",
            "org_gram": "org_gram_na"}


def test_na_links_explicit_and_by_name():
    got = run_js(f"console.log(JSON.stringify(naLinks({json.dumps(NA_LINK_FIELDS)})))")
    assert got == NA_LINKS


def test_python_reviewer_links_the_same_way():
    import sys
    sys.path.insert(0, str(ROOT / "src"))
    from cwqc.review import na_links
    assert na_links(NA_LINK_FIELDS) == NA_LINKS


def test_na_box_ticked_counts_as_answered():
    fields = [F("specimen_id"), F("morphology"), F("morphology_na", "checkbox")]
    st = statuses(fields, {"specimen_id": R("DEMO-0001"), "morphology": R(None), "morphology_na": R("checked")})
    assert st["morphology"][0] == "NOT_IN_EXPORT" and st["morphology"][1] == "N/A"
    assert st["morphology"][2].startswith("N/A box ticked")


def test_blank_comment_without_na_tick_is_missing():
    fields = [F("specimen_id"), F("comments", required=False), F("comments_na", "checkbox")]
    st = statuses(fields, {"specimen_id": R("DEMO-0001"), "comments": R(None), "comments_na": R("unchecked")})
    assert st["comments"][0] == "MISSING"
    # without an N/A box, an optional comment may stay blank
    st = statuses([F("specimen_id"), F("comments", required=False)], {"comments": R(None)})
    assert st["comments"][0] == "NOT_IN_EXPORT"


def test_na_box_unclear_or_contradicting_goes_to_review():
    fields = [F("specimen_id"), F("morphology"), F("morphology_na", "checkbox")]
    st = statuses(fields, {"morphology": R(None), "morphology_na": R("checked", 0.5)})
    assert st["morphology"][0] == "REVIEW"
    st = statuses(fields, {"morphology": R("GPC"), "morphology_na": R("checked")})
    assert st["morphology"][0] == "REVIEW"


def test_na_tick_still_compared_with_export():
    fields = [F("specimen_id"), F("comments", required=False), F("comments_na", "checkbox")]
    read = {"specimen_id": R("DEMO-0001"), "comments": R(None), "comments_na": R("checked")}
    assert statuses(fields, read, {"comments": "Comments"}, {"Comments": "plate re-read"})["comments"][0] == "MISMATCH"
    assert statuses(fields, read, {"comments": "Comments"}, {"Comments": ""})["comments"][0] == "BLANK"


def test_required_blank_without_na_box_unchanged():
    st = statuses([F("specimen_id"), F("reader", "initials")], {"reader": R(None)})
    assert st["reader"][0] == "MISSING"


# ---------- unused table rows
ROW_FIELDS = [F("specimen_id"),
              F("isolate_a_org"), F("isolate_a_count"), F("isolate_a_frozen", "checkbox"),
              F("isolate_b_org"), F("isolate_b_count"), F("isolate_b_frozen", "checkbox"),
              F("row_5_qty"), F("row_5_org"),
              F("zone_fep_mm"), F("zone_mem_mm")]  # zone_* is not a row: a blank drug row stays missing


def test_unused_rows_are_not_missing_but_partly_filled_rows_are():
    read = {"specimen_id": R("DEMO-0001"), "isolate_a_org": R("KPNE"), "isolate_a_count": R("150"),
            "isolate_a_frozen": R("checked"), "isolate_b_org": R(None), "isolate_b_count": R(None),
            "isolate_b_frozen": R("unchecked"), "row_5_qty": R(None), "row_5_org": R("GPC"),
            "zone_fep_mm": R(None), "zone_mem_mm": R(None)}
    st = statuses(ROW_FIELDS, read)
    assert st["isolate_b_org"][0] == "NOT_IN_EXPORT" and st["isolate_b_count"][0] == "NOT_IN_EXPORT"
    assert st["isolate_b_org"][2].startswith("unused table row")
    assert st["row_5_qty"][0] == "MISSING"                       # the row is used, so its blank is a finding
    assert st["zone_fep_mm"][0] == "MISSING" and st["zone_mem_mm"][0] == "MISSING"


def test_unused_row_needs_every_entry_read_clearly():
    read = {"isolate_b_org": R(None), "isolate_b_count": R(None, 0.5), "isolate_b_frozen": R("unchecked")}
    assert statuses(ROW_FIELDS, read)["isolate_b_org"][0] == "MISSING"
    read = {"isolate_b_org": R(None), "isolate_b_count": R(None), "isolate_b_frozen": R("checked")}  # a tick uses the row
    assert statuses(ROW_FIELDS, read)["isolate_b_org"][0] == "MISSING"


def test_unused_row_still_compared_with_export():
    read = {"specimen_id": R("DEMO-0001"), "isolate_b_org": R(None), "isolate_b_count": R(None),
            "isolate_b_frozen": R("unchecked")}
    cols = {"isolate_b_org": "Isolate B organism"}
    assert statuses(ROW_FIELDS, read, cols, {"Isolate B organism": "PAER"})["isolate_b_org"][0] == "MISMATCH"
    assert statuses(ROW_FIELDS, read, cols, {"Isolate B organism": "N/A"})["isolate_b_org"][0] == "BLANK"


def test_python_reviewer_finds_the_same_unused_rows():
    import sys
    sys.path.insert(0, str(ROOT / "src"))
    from cwqc.extract import FieldReading
    from cwqc.review import unused_rows
    vals = {"isolate_a_org": "KPNE", "isolate_a_count": "150", "isolate_a_frozen": "checked",
            "isolate_b_org": None, "isolate_b_count": None, "isolate_b_frozen": "unchecked",
            "row_5_qty": None, "row_5_org": "GPC", "zone_fep_mm": None, "zone_mem_mm": None}
    got = unused_rows(ROW_FIELDS, {k: FieldReading(v, 0.95) for k, v in vals.items()})
    assert got == {"isolate_b_org", "isolate_b_count", "isolate_b_frozen"}
    js = run_js(f"console.log(JSON.stringify([...unusedRows({json.dumps(ROW_FIELDS)},"
                f"{json.dumps({k: R(v) for k, v in vals.items()})})].sort()))")
    assert js == sorted(got)


ROW_EDGE_FIELDS = [F("specimen_id"),
                   F("row_3_qty"), F("row_3_org"), F("row_3_na", "checkbox"),      # a row with its own N/A box
                   F("organism_id_method"), F("organism_id_result"),                # not a table row
                   F("iso_a_org"), F("iso_a_count"), F("iso_b_org"), F("iso_b_count"),  # a table left all blank
                   F("line_1_note")]                                                # a one-entry "row" is not a row
ROW_EDGE_READ = {k["name"]: R("unchecked" if k["type"] == "checkbox" else None) for k in ROW_EDGE_FIELDS}


def test_rows_that_are_never_unused():
    st = statuses(ROW_EDGE_FIELDS, ROW_EDGE_READ)
    assert st["row_3_qty"][0] == "MISSING" and st["row_3_qty"][2].startswith("blank and its N/A box")
    assert st["organism_id_method"][0] == "MISSING" and st["organism_id_result"][0] == "MISSING"
    assert st["iso_a_org"][0] == "MISSING" and st["iso_a_count"][0] == "MISSING"   # first row of an all-blank table
    assert st["iso_b_org"][0] == "NOT_IN_EXPORT"                                    # the rest are unused
    assert st["line_1_note"][0] == "MISSING"


def test_python_reviewer_agrees_on_rows_that_are_never_unused():
    import sys
    sys.path.insert(0, str(ROOT / "src"))
    from cwqc.extract import FieldReading
    from cwqc.review import unused_rows
    got = unused_rows(ROW_EDGE_FIELDS, {k: FieldReading(v["value"], v["confidence"]) for k, v in ROW_EDGE_READ.items()})
    assert got == {"iso_b_org", "iso_b_count"}
    js = run_js(f"console.log(JSON.stringify([...unusedRows({json.dumps(ROW_EDGE_FIELDS)},{json.dumps(ROW_EDGE_READ)})].sort()))")
    assert js == sorted(got)
# ---------- unsure blanks
def test_unsure_blank_goes_to_review_with_or_without_export():
    fields = [F("specimen_id"), F("reader", "initials"), F("count", "number"), F("comments", required=False)]
    read = {"specimen_id": R("DEMO-0001"), "reader": R(None, 0.6), "count": R(None, 0.6), "comments": R(None, 0.4)}
    st = statuses(fields, read, {"count": "Count"}, {"Count": ""})
    assert st["reader"][0] == "REVIEW"                          # no export column: was hidden as "not in export"
    assert st["count"][0] == "REVIEW"                           # export blank too: was "blank on both"
    assert st["comments"][0] == "NOT_IN_EXPORT"                 # optional entries are unchanged
    assert st["reader"][2].startswith("blank, but less than 80% sure")


def test_entry_missing_from_the_reading_goes_to_review():
    st = statuses([F("specimen_id"), F("reader", "initials")], {"specimen_id": R("DEMO-0001")})
    assert st["reader"][0] == "REVIEW" and st["reader"][2] == "not read"


def test_unsure_blank_with_an_na_box_goes_to_review():
    fields = [F("specimen_id"), F("comments", required=False), F("comments_na", "checkbox")]
    st = statuses(fields, {"comments": R(None, 0.5), "comments_na": R("unchecked")})
    assert st["comments"][0] == "REVIEW"                        # optional, but it has an N/A box
    st = statuses(fields, {"comments": R(None, 0.5), "comments_na": R("checked")})
    assert st["comments"][0] == "REVIEW"                        # the box is ticked, but the blank is unsure


def test_unsure_blank_counts_as_compared_only_with_column_and_record():
    fields = [F("specimen_id"), F("count", "number")]
    got = run_js(f"""
const mk=(rec)=>{{const f={{fields:{json.dumps(fields)},subject:'specimen_id',map:{{count:'Count'}},
  records:new Map(rec?[['demo0001',{{_id:'DEMO-0001',Count:'12'}}]]:[])}};
  return tally(compare({{read:{{specimen_id:{{value:'DEMO-0001',confidence:.95}},count:{{value:null,confidence:.5}}}},file:{{name:'x.pdf'}}}},f))}};
console.log(JSON.stringify([mk(true).cmp,mk(false).cmp,mk(true).review,mk(false).review]))""")
    assert got == [1, 0, 1, 1]


# ---------- the subject ID
ID_CASES = [("DEMO-001", "DEMO-1001", True), ("DEMO-1001", "DEMO-1002", True), ("DEMO1001", "demo-1001", False),
            ("DEMO-1001", "DEMO-1001X", True), ("DEMO-1001", "DEMO-2002", False), ("", "DEMO-1", False),
            ("DEMO-0110", "DEMO-0101", False)]


def test_one_off_matches_python():
    import sys
    sys.path.insert(0, str(ROOT / "src"))
    from cwqc.review import one_off
    js = run_js(f"console.log(JSON.stringify({json.dumps(ID_CASES)}.map(([a,b])=>oneOff(a,b))))")
    assert js == [c[2] for c in ID_CASES] == [one_off(a, b) for a, b, _ in ID_CASES]


def id_rows(sid, file, records, conf=0.95):
    fields = [F("specimen_id"), F("count", "number")]
    return run_js(f"""
const f={{fields:{json.dumps(fields)},subject:'specimen_id',map:{{}},records:new Map({json.dumps(records)}.map(i=>[normId(i),{{_id:i}}]))}};
const q={{read:{{specimen_id:{{value:{json.dumps(sid)},confidence:{conf}}},count:{{value:'3',confidence:.95}}}},file:{{name:{json.dumps(file)}}}}};
const rows=compare(q,f).filter(r=>r.field==='specimen_id');
console.log(JSON.stringify({{subj:q.subj,via:q.subjVia,rows:rows.map(r=>[r.status,r.evidence])}}))""")


def test_subject_id_checked_against_the_matched_record():
    got = id_rows("DEMO-001", "AST_DEMO-1001.pdf", ["DEMO-1001", "DEMO-1002"])   # the DEMO-1001 run's misread
    assert got["subj"] == "DEMO-1001" and got["rows"][0][0] == "REVIEW" and "one character apart" in got["rows"][0][1]
    got = id_rows("DEMO-001", "scan7.pdf", ["DEMO-1001", "DEMO-2002"])           # no record: never attached to a close one
    assert got["subj"] == "DEMO-001" and got["rows"][0][0] == "REVIEW" and "DEMO-1001" in got["rows"][0][1]
    got = id_rows("DEMO-1002", "scan7.pdf", ["DEMO-1001"])                       # maybe another specimen: still not attached
    assert got["subj"] == "DEMO-1002" and "not matched to it" in got["rows"][0][1]
    got = id_rows("DEMO-001", "scan7.pdf", ["DEMO-1001", "DEMO-0001"])           # two close records: nothing to suggest
    assert got["rows"] == []
    got = id_rows("DEMO-2002", "AST_DEMO-1001.pdf", ["DEMO-1001", "DEMO-2002X"])  # matched by file name, ID differs
    assert got["rows"][0][0] == "MISMATCH"
    assert id_rows(None, "AST_DEMO-1001.pdf", ["DEMO-1001"])["rows"][0][0] == "MISSING"
    assert id_rows(None, "AST_DEMO-1001.pdf", ["DEMO-1001"], conf=0.5)["rows"][0][0] == "REVIEW"
    assert id_rows("DEMO-1001", "x.pdf", ["DEMO-1001"])["rows"] == []           # exact: nothing to report


def test_id_rows_do_not_change_the_score():
    fields = [F("specimen_id"), F("count", "number")]
    got = run_js(f"""
const f={{fields:{json.dumps(fields)},subject:'specimen_id',map:{{count:'Count'}},records:new Map([['demo1001',{{_id:'DEMO-1001',Count:'3'}}]])}};
const t=tally(compare({{read:{{specimen_id:{{value:'DEMO-001',confidence:.95}},count:{{value:'3',confidence:.95}}}},file:{{name:'AST_DEMO-1001.pdf'}}}},f));
console.log(JSON.stringify([t.cmp,t.match,t.review]))""")
    assert got == [1, 1, 1]


def test_subject_id_cross_check_one_character_apart_is_review():
    got = run_js("""
const forms=[{uid:'w1',name:'GS',subject:'specimen_id',fields:[{name:'specimen_id',type:'text'},{name:'wf',type:'text'}]},
             {uid:'w2',name:'AST',subject:'specimen_id',fields:[{name:'specimen_id',type:'text'},{name:'wf',type:'text'}]}];
function byUid(u){return forms.find(f=>f.uid===u)}
function ref(s){return{x:byUid(s.f)?.fields.find(x=>x.name===s.field)}}
const rd=(id,wf)=>({specimen_id:{value:id,confidence:.95},wf:{value:wf,confidence:.95}});
S.filled=[{form:'w1',subj:'DEMO-1001',read:rd('DEMO-1001','BAL')},{form:'w2',subj:'DEMO-1001',read:rd('DEMO-001','ETA')}];
S.checks=[{name:'id',rel:'same',a:{f:'w1',field:'specimen_id'},b:{f:'w2',field:'specimen_id'}},
          {name:'wf',rel:'same',a:{f:'w1',field:'wf'},b:{f:'w2',field:'wf'}}];
crossCheck();console.log(JSON.stringify(S.cross.map(x=>x.status)))""")
    assert got == ["REVIEW", "FAIL"]   # the workflow mismatch still fails


# ---------- export columns shared by several entries (a pick-one set)
GENUS = ["Klebsiella", "Escherichia", "Enterobacter"]
GROUP_FIELDS = [F("specimen_id")] + [F(f"genus_{g.lower()}", "checkbox", label=g) for g in GENUS] + [
    F("genus_other_box", "checkbox", label="Other")] + [
    F(f"species_{g.lower()}", required=False) for g in GENUS] + [F("genus_other", required=False)]
GROUP_COLS = {**{f"genus_{g.lower()}": "Genus" for g in GENUS}, "genus_other_box": "Genus", "genus_other": "Genus",
              **{f"species_{g.lower()}": "Species" for g in GENUS}}


def group_read(ticked=None, species=None, other=None):
    read = {"specimen_id": R("DEMO-0001")}
    for g in GENUS:
        read[f"genus_{g.lower()}"] = R("checked" if g == ticked else "unchecked")
        read[f"species_{g.lower()}"] = R(species if g == ticked else None)
    read["genus_other_box"] = R("checked" if other else "unchecked")
    read["genus_other"] = R(other)
    return read


TWICE = [F("specimen_id"), F("repeat_p1", "checkbox", label="Repeat performed"),
         F("repeat_p2", "checkbox", label="Repeat performed")]
YESNO = [F("specimen_id"), F("frozen_yes", "checkbox", label="Yes"), F("frozen_no", "checkbox", label="No")]
NA_DUP = [F("specimen_id"), F("received"), F("received_p2", required=False),
          F("received_p2_na", "checkbox", label="N/A")]
# (fields, columns, readings, export record) -> statuses that must hold, on the page and in Python alike
GROUP_CASES = {
    "ticked genus and its species": (GROUP_FIELDS, GROUP_COLS, group_read("Klebsiella", "pneumoniae"),
        {"Genus": "Klebsiella", "Species": "pneumoniae"},
        {"genus_klebsiella": "MATCH", "species_klebsiella": "MATCH", "genus_escherichia": "SHARED",
         "species_escherichia": "SHARED", "genus_other": "SHARED", "genus_other_box": "SHARED"}),
    "wrong genus": (GROUP_FIELDS, GROUP_COLS, group_read("Klebsiella", "pneumoniae"),
        {"Genus": "Escherichia", "Species": "coli"},
        {"genus_klebsiella": "MISMATCH", "species_klebsiella": "MISMATCH", "genus_escherichia": "SHARED"}),
    "nothing ticked": (GROUP_FIELDS, GROUP_COLS, group_read(), {"Genus": "Klebsiella", "Species": "pneumoniae"},
        {"genus_klebsiella": "MISMATCH", "genus_escherichia": "SHARED", "species_klebsiella": "MISMATCH",
         "species_escherichia": "SHARED"}),
    "nothing on either side": (GROUP_FIELDS, GROUP_COLS, group_read(), {"Genus": "", "Species": ""},
        {"genus_klebsiella": "BLANK", "species_klebsiella": "BLANK", "species_escherichia": "SHARED"}),
    "species line under the ticked genus left blank": (GROUP_FIELDS, GROUP_COLS, group_read("Escherichia"),
        {"Genus": "Escherichia", "Species": "coli"},
        {"genus_escherichia": "MATCH", "species_escherichia": "MISMATCH", "species_klebsiella": "SHARED"}),
    "other ticked and written": (GROUP_FIELDS, GROUP_COLS, group_read(other="Citrobacter"),
        {"Genus": "Citrobacter", "Species": ""},
        {"genus_other": "MATCH", "genus_other_box": "SHARED", "genus_klebsiella": "SHARED"}),
    "same box printed twice is not a set": (TWICE, {"repeat_p1": "Repeat", "repeat_p2": "Repeat"},
        {"specimen_id": R("DEMO-0001"), "repeat_p1": R("checked"), "repeat_p2": R("checked")}, {"Repeat": "Yes"},
        {"repeat_p1": "MATCH", "repeat_p2": "MATCH"}),
    "yes box against TRUE": (YESNO, {"frozen_yes": "Frozen", "frozen_no": "Frozen"},
        {"specimen_id": R("DEMO-0001"), "frozen_yes": R("checked"), "frozen_no": R("unchecked")}, {"Frozen": "TRUE"},
        {"frozen_yes": "MATCH", "frozen_no": "SHARED"}),
    "yes box against Y": (YESNO, {"frozen_yes": "Frozen", "frozen_no": "Frozen"},
        {"specimen_id": R("DEMO-0001"), "frozen_yes": R("checked"), "frozen_no": R("unchecked")}, {"Frozen": "Y"},
        {"frozen_yes": "MATCH"}),
    "no box against N": (YESNO, {"frozen_yes": "Frozen", "frozen_no": "Frozen"},
        {"specimen_id": R("DEMO-0001"), "frozen_yes": R("unchecked"), "frozen_no": R("checked")}, {"Frozen": "N"},
        {"frozen_no": "MATCH", "frozen_yes": "SHARED"}),
    "a ticked no box against an empty export": (YESNO, {"frozen_yes": "Frozen", "frozen_no": "Frozen"},
        {"specimen_id": R("DEMO-0001"), "frozen_yes": R("unchecked"), "frozen_no": R("checked")}, {"Frozen": ""},
        {"frozen_no": "MISMATCH", "frozen_yes": "SHARED"}),
    "an entry whose N/A box is ticked is skipped": (NA_DUP, {"received": "Received", "received_p2": "Received"},
        {"specimen_id": R("DEMO-0001"), "received": R("2026-04-13"), "received_p2": R(None),
         "received_p2_na": R("checked")}, {"Received": "2026-04-13"},
        {"received": "MATCH", "received_p2": "SHARED"}),
    "N/A or a dash carries nothing": (GROUP_FIELDS, GROUP_COLS,
        {**group_read("Klebsiella", "pneumoniae"), "species_escherichia": R("-"), "species_enterobacter": R("N/A")},
        {"Genus": "Klebsiella", "Species": "pneumoniae"},
        {"species_klebsiella": "MATCH", "species_escherichia": "SHARED", "species_enterobacter": "SHARED"}),
    "N/A against an empty export is blank on both": (GROUP_FIELDS, GROUP_COLS,
        {**group_read(), "species_klebsiella": R("N/A")}, {"Genus": "", "Species": ""},
        {"species_klebsiella": "BLANK", "genus_klebsiella": "BLANK"}),
    "a ticked box outside any set does not pick the lead": (GROUP_FIELDS + [F("media_enterobacter", "checkbox")],
        GROUP_COLS, {**group_read(), "media_enterobacter": R("checked")}, {"Genus": "Klebsiella", "Species": ""},
        {"genus_klebsiella": "MISMATCH", "genus_enterobacter": "SHARED"}),
    "a required entry of an unused row is skipped": (
        [F("specimen_id"), F("row_1_org"), F("row_1_qty"), F("row_2_org"), F("row_2_qty")],
        {"row_1_org": "Organism", "row_2_org": "Organism", "row_1_qty": "Qty", "row_2_qty": "Qty"},
        {"specimen_id": R("DEMO-0001"), "row_1_org": R("E. coli"), "row_1_qty": R("3+"),
         "row_2_org": R(None), "row_2_qty": R(None)}, {"Organism": "E. coli", "Qty": "3+"},
        {"row_1_org": "MATCH", "row_2_org": "SHARED", "row_2_qty": "SHARED"}),
    "an entry with its own N/A box is never skipped": (NA_DUP, {"received": "Received", "received_p2": "Received"},
        {"specimen_id": R("DEMO-0001"), "received": R("2026-04-13"), "received_p2": R(None),
         "received_p2_na": R("unchecked")}, {"Received": "2026-04-13"},
        {"received": "MATCH", "received_p2": "MISSING"}),
}


def py_review(tmp_path, monkeypatch, fields, cols, read, rec):
    import sys
    sys.path.insert(0, str(ROOT / "src"))
    from cwqc import export as E, mapping as M, review as RV, schema as S
    monkeypatch.setattr(S, "LIBRARY", tmp_path)
    monkeypatch.setattr(M, "MAPS", tmp_path / "maps")
    S.load_schema.cache_clear()
    S.save_form("GRP", {"title": "t", "pages": 1, "fields": fields})
    x = tmp_path / "e.csv"
    heads = sorted(set(cols.values()))
    x.write_text("Subject," + ",".join(heads) + "\nDEMO-0001," + ",".join(rec.get(h, "") for h in heads) + "\n")
    ex = E.load(x)
    M.save("GRP", ex.forms()[0], [{"field": k, "column": c} for k, c in cols.items()], "Subject")
    try:
        return RV, RV.review_one(None, "GRP", ex, subject="DEMO-0001",
                                 mock_values={k: v["value"] for k, v in read.items()})
    finally:
        S.load_schema.cache_clear()


@pytest.mark.parametrize("case", GROUP_CASES)
def test_a_pick_one_set_compares_only_what_is_filled(case):
    fields, cols, read, rec, want = GROUP_CASES[case]
    st = statuses(fields, read, cols, rec)
    assert {k: st[k][0] for k in want} == want


@pytest.mark.parametrize("case", GROUP_CASES)
def test_python_reviewer_agrees_on_pick_one_sets(tmp_path, monkeypatch, case):
    fields, cols, read, rec, want = GROUP_CASES[case]
    RV, rows = py_review(tmp_path, monkeypatch, fields, cols, read, rec)
    st = {r.field: r.status for r in rows}
    assert {k: st[k] for k in want} == want
    form = {"fields": fields, "subject": "specimen_id", "map": cols,
            "records": {"demo0001": {"_id": "DEMO-0001", **rec}}}
    t = run_js(f"""const f={json.dumps(form)};f.records=new Map(Object.entries(f.records));
console.log(JSON.stringify(tally(compare({{read:{json.dumps(read)},file:{{name:'x.pdf'}}}},f))))""")
    sc = RV.score(rows)
    assert (t["match"], t["mismatch"], t["cmp"]) == (sc["match"], sc["mismatch"], sc["compared"])


def test_a_set_box_keeps_its_own_reading_for_cross_checks(tmp_path, monkeypatch):
    fields, cols, read, rec, _ = GROUP_CASES["ticked genus and its species"]
    _, rows = py_review(tmp_path, monkeypatch, fields, cols, read, rec)
    by = {r.field: r for r in rows}
    assert by["genus_klebsiella"].status == "MATCH" and by["genus_klebsiella"].worksheet == "checked"


def test_workbook_lists_set_entries(tmp_path, monkeypatch):
    fields, cols, read, rec, _ = GROUP_CASES["ticked genus and its species"]
    RV, rows = py_review(tmp_path, monkeypatch, fields, cols, read, rec)
    assert {"SHARED", "MATCH"} <= {r.status for r in rows}
    RV.write_workbook(rows, tmp_path / "out.xlsx")      # every status has a sort place and a colour
    assert (tmp_path / "out.xlsx").exists()
