"""Ground truth for the synthetic study: isolates, replicate MIC reads, worksheet
status marks, Do Not Send boxes, handwriting scenarios, and the EDC export with
seeded discrepancies. Every image and PDF is rendered from these objects, so the
answer key is exact by construction.
"""
import random
from dataclasses import dataclass, field

from . import config as C

# Per-worksheet scenarios: how values and marks are put on paper.
#   typed      printed results, handwritten ticks and signatures only
#   manual     every result handwritten (manual read sheet)
#   corrected  printed results with good-documentation-practice corrections
#              (single strike-through, new value, initials and date)
#   messy      handwritten with a few genuinely ambiguous marks that a reader
#              (human or model) should send to review instead of guessing
SCENARIOS = ("typed", "manual", "corrected", "messy")

RUN_PLANS = {
    901: dict(test_date="11/24/2026", sheet_date="11/25/2026", file_date="25nov2026",
              qc=[("ATCC-25922", "typed"), ("ATCC-27853", "corrected"), ("ATCC-29213", "typed")],
              patients=[("Escherichia coli", "typed"), ("Klebsiella pneumoniae", "manual"),
                        ("Pseudomonas aeruginosa", "corrected"),
                        ("Acinetobacter baumannii complex", "messy"),
                        ("Staphylococcus aureus", "manual"),
                        ("Enterobacter cloacae complex", "typed")],
              update=dict(file_date="02dec2026", sheet_date="12/02/2026", patient_index=1),
              mixed_purity=3),
    902: dict(test_date="11/26/2026", sheet_date="11/27/2026", file_date="27nov2026",
              qc=[("ATCC-25922", "manual"), ("ATCC-29213", "typed")],
              patients=[("Klebsiella pneumoniae", "messy"), ("Staphylococcus aureus", "corrected"),
                        ("Escherichia coli", "typed"), ("Pseudomonas aeruginosa", "manual")],
              qc_out_of_range=("ATCC-25922", "DEMO-GN-A"),
              mixed_purity=0),
}


@dataclass
class Isolate:
    iso_no: str
    accession: str
    subject: str
    organism: str
    family: str
    is_qc: bool
    panels: list
    positions: list
    scenario: str
    colony: str
    purity: str = "pure"
    true: dict = field(default_factory=dict)        # (panel, drug) -> offset
    qc_range: dict = field(default_factory=dict)    # (panel, drug) -> (lo_off, hi_off)
    comment: str = ""

    @property
    def label(self):
        return self.iso_no


@dataclass
class Cell:
    run: int
    pos: int
    rep: int
    panel: str
    drug: str
    lo: float
    value: str                 # final value the sheet means
    mode: str                  # typed | hand | corrected | ambiguous
    printed: str = ""          # struck-through / overwritten value, if any
    dns: bool = False
    ambiguity: str = ""        # overwrite | lt_only | one_seven
    sheet: str = "original"    # original | update


@dataclass
class PanelMark:
    run: int
    pos: int
    panel: str
    status: str                # final status the sheet means
    mark: str = "clear"        # clear | corrected | straddle
    prior: str = ""            # crossed-out status for corrections
    recorded_by: str = ""
    colony_count: str = ""
    sheet: str = "original"


@dataclass
class Run:
    number: int
    plan: dict
    isolates: list = field(default_factory=list)
    cells: list = field(default_factory=list)
    marks: list = field(default_factory=list)


def _jitter(rng, k):
    return min(C.WELLS_PER_DRUG, max(0, k + rng.choice([-1, 0, 0, 0, 0, 0, 0, 0, 1])))


def _true_offset(rng, p_res):
    if rng.random() < p_res:
        return rng.choice([6, 7, 8, 8])
    return rng.choices([0, 1, 2, 3, 4], weights=[30, 25, 20, 15, 10])[0]


def build_run(number, rng, subject_counter, iso_counter):
    plan = RUN_PLANS[number]
    run = Run(number, plan)
    pos = 1
    for strain, scen in plan["qc"]:
        org, panels = C.QC_STRAINS[strain]
        iso = Isolate(strain, "", "", org, C.ORGANISMS[org][0], True, panels, [pos], scen,
                      C.ORGANISMS[org][3])
        srng = random.Random(f"qc-{strain}")  # QC targets are fixed across runs
        for panel in panels:
            for drug, lo in C.PANELS[panel]:
                t = srng.randint(2, 5)
                iso.true[(panel, drug)] = t
                iso.qc_range[(panel, drug)] = (t - 1, t + 1)
        run.isolates.append(iso)
        pos += 1
    for org, scen in plan["patients"]:
        family, panels, p_res, colony = C.ORGANISMS[org]
        subject_counter[0] += 1
        iso_counter[0] += 1
        subj = f"{C.STUDY.split('-')[0]}-{C.SITE}-{subject_counter[0]:04d}"
        iso = Isolate(str(iso_counter[0]), f"{subj}-1", subj, org, family, False, panels,
                      [pos, pos + 1, pos + 2], scen, colony)
        for panel in panels:
            for drug, lo in C.PANELS[panel]:
                iso.true[(panel, drug)] = _true_offset(rng, p_res)
        run.isolates.append(iso)
        pos += 3
    if plan.get("mixed_purity") is not None:
        pts = [i for i in run.isolates if not i.is_qc]
        pts[plan["mixed_purity"]].purity = "mixed"
    _make_reads(run, rng)
    return run


def _staff(rng):
    return rng.choice(C.STAFF)


def _make_reads(run, rng):
    plan = run.plan
    oor = plan.get("qc_out_of_range")
    for iso in run.isolates:
        tech = _staff(rng)
        for rep, pos in enumerate(iso.positions):
            for panel in iso.panels:
                status = "Approved"
                if not iso.is_qc:
                    status = rng.choices(C.STATUS_OPTIONS, weights=[88, 8, 4])[0]
                mark = PanelMark(run.number, pos, panel, status, recorded_by=tech[0],
                                 colony_count=f"{rng.uniform(2.1, 7.8):.1f}x10^5")
                run.marks.append(mark)
                drugs = C.PANELS[panel]
                for drug, lo in drugs:
                    k = iso.true[(panel, drug)]
                    if not iso.is_qc:
                        k = _jitter(rng, k)
                    elif rng.random() < 0.1:
                        k = min(C.WELLS_PER_DRUG - 1, max(1, k + rng.choice([-1, 1])))
                    mode = "typed" if iso.scenario in ("typed", "corrected") else "hand"
                    cell = Cell(run.number, pos, rep, panel, drug, lo, C.offset_to_result(lo, k), mode)
                    cell.dns = (not iso.is_qc) and rng.random() < 0.03
                    run.cells.append(cell)
                if oor and iso.iso_no == oor[0] and panel == oor[1]:
                    c = next(c for c in run.cells if c.pos == pos and c.panel == panel
                             and c.drug == drugs[4][0])
                    lo_off, hi_off = iso.qc_range[(panel, c.drug)]
                    c.value = C.offset_to_result(c.lo, min(C.WELLS_PER_DRUG - 1, hi_off + 2))
        _apply_scenario(run, iso, rng)


def _cells_of(run, iso, panel=None):
    return [c for c in run.cells if c.pos in iso.positions and (panel is None or c.panel == panel)
            and c.sheet == "original"]


def _marks_of(run, iso):
    return [m for m in run.marks if m.pos in iso.positions and m.sheet == "original"]


def _apply_scenario(run, iso, rng):
    cells = _cells_of(run, iso)
    marks = _marks_of(run, iso)
    if iso.scenario == "corrected":
        on_scale = [c for c in cells if not c.dns and c.value[0].isdigit()]
        for c in rng.sample(on_scale, min(3, len(on_scale))):
            k = C.result_to_offset(c.lo, c.value)
            wrong = k + (1 if k < 7 else -1)
            c.printed, c.mode = C.offset_to_result(c.lo, wrong), "corrected"
        if not iso.is_qc:
            m = rng.choice(marks)
            m.prior, m.status, m.mark = "Approved", "Repeat", "corrected"
    elif iso.scenario == "messy":
        pool = [c for c in cells if not c.dns]
        kinds = ["overwrite", "lt_only", "one_seven"]
        for kind in kinds:
            if kind == "lt_only":
                cand = [c for c in pool if c.value.startswith("<=") and not c.ambiguity]
            elif kind == "one_seven":
                cand = [c for c in pool if c.value in ("1", "16") and not c.ambiguity]
            else:
                cand = [c for c in pool if c.value[0].isdigit() and not c.ambiguity]
            if not cand:
                continue
            c = rng.choice(cand)
            c.mode, c.ambiguity = "ambiguous", kind
            if kind == "overwrite":
                k = C.result_to_offset(c.lo, c.value)
                c.printed = C.offset_to_result(c.lo, max(1, min(7, k + rng.choice([-1, 1]))))
        straddle = [m for m in marks if m.status == "Approved"]
        if straddle:
            m = rng.choice(straddle)
            m.mark = "straddle"
    # Comments the tech writes on the sheet.
    notes = []
    for m in marks:
        if m.status == "Repeat":
            notes.append(f"Pos{m.pos} {m.panel[-4:]} rpt - GC weak")
        elif m.status == "Do Not Transfer":
            notes.append(f"Pos{m.pos} {m.panel[-4:]} DNT - contam.")
    if iso.purity == "mixed":
        notes.insert(0, "Purity mixed - see photo")
    iso.comment = "; ".join(notes[:2])


def make_update(run, rng):
    """Re-issued worksheet for one isolate: the Repeat replicate is retested and approved."""
    up = run.plan.get("update")
    if not up:
        return None
    iso = [i for i in run.isolates if not i.is_qc][up["patient_index"]]
    marks = _marks_of(run, iso)
    if not any(m.status == "Repeat" for m in marks):
        marks[0].status = "Repeat"  # guarantee the story: one replicate needed a repeat
        _apply_scenario_comment(iso, marks)
    for m in marks:
        # The re-issued sheet is a fresh LIMS printout: typed values, clean marks.
        nm = PanelMark(**{**m.__dict__, "sheet": "update", "mark": "clear", "prior": ""})
        if m.status == "Repeat":
            nm.status = "Approved"
            nm.colony_count = f"{rng.uniform(2.1, 7.8):.1f}x10^5"
        run.marks.append(nm)
    retested = {(m.pos, m.panel) for m in marks if m.status == "Repeat"}
    for c in _cells_of(run, iso):
        nc = Cell(**{**c.__dict__, "sheet": "update", "mode": "typed", "printed": "", "ambiguity": ""})
        if (c.pos, c.panel) in retested:
            nc.value = C.offset_to_result(c.lo, _jitter(rng, iso.true[(c.panel, c.drug)]))
        run.cells.append(nc)
    iso.comment = "Re-issued: repeat replicate retested and approved"
    return iso


def _apply_scenario_comment(iso, marks):
    m = next(m for m in marks if m.status == "Repeat")
    note = f"Pos{m.pos} {m.panel[-4:]} rpt - GC weak"
    iso.comment = note if not iso.comment else f"{note}; {iso.comment}"


# --------------------------------------------------------------------------- answer key

def expected_action(cell, mark):
    """What a correct extractor should do with this cell. A status that can't be read
    blocks the whole panel replicate; a clear non-Approved status or a Do Not Send
    mark excludes the cell whatever its value looks like."""
    if mark.mark == "straddle":
        return "review"
    if mark.status != "Approved" or cell.dns:
        return "exclude"
    if cell.ambiguity in ("overwrite", "lt_only"):
        return "review"
    return "extract"


def also_acceptable(cell, action):
    """A '1' that reads as '7': extracting 1 or flagging it are both defensible."""
    return "review" if action == "extract" and cell.ambiguity == "one_seven" else ""


def final_sheets(run):
    """(pos, panel) -> 'update' when a newer worksheet supersedes the original."""
    return {(c.pos, c.panel): "update" for c in run.cells if c.sheet == "update"}
