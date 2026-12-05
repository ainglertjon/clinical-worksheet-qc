"""Generate the synthetic dataset.

    python -m cwqc.susceptibility.synth.generate --out data/susceptibility --seed 20261204

Writes scanned-style worksheet PDFs (typed, handwritten, corrected and ambiguous
entries), BMD plate images, purity plate photos, an EDC export with seeded
discrepancies, and an answer key describing exactly what is on every page.
"""
import argparse
import csv
import json
import random
import shutil
from pathlib import Path

from .. import vocab as C
from . import truth as T
from .hand import HAND_CANDIDATES, SCRIPT_CANDIDATES, Writer, find_font
from .plates import plate_map, render_bmd, render_purity
from .worksheet import Fonts, Sheet, write_pdf

EDC_COLS = ["STUDYID", "REFLABISOLATENO", "SPECID", "SUBJECT", "ORGANISM", "PANELNAME", "RUNNUMBER",
            "RUNPOSITION", "TESTCODE", "TESTDESC", "TESTDATE", "TESTRSLT", "TESTUNIT"]


def write_csv(path, rows, cols=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    cols = cols or (list(rows[0].keys()) if rows else [])
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default="data/susceptibility")
    ap.add_argument("--seed", type=int, default=20261204)
    ap.add_argument("--hand-fonts", nargs="*", help="handwriting .ttf files to use instead of system fonts")
    ap.add_argument("--runs", nargs="*", type=int, default=sorted(T.RUN_PLANS))
    args = ap.parse_args(argv)

    rng = random.Random(args.seed)
    out = Path(args.out)
    for sub in ("raw", "edc", "answer_key", "reference"):
        if (out / sub).exists():
            shutil.rmtree(out / sub)
    hand_fonts = args.hand_fonts or find_font(HAND_CANDIDATES)
    script_fonts = args.hand_fonts or find_font(SCRIPT_CANDIDATES)
    writers = {n: Writer(n, i, rng, hand_fonts, script_fonts) for n, i in C.STAFF + [C.DIRECTOR]}
    marker = Writer("Marker Pen", "MP", rng, hand_fonts, script_fonts)
    marker.ink, marker.pen, marker.pressure = (14, 14, 18), 4.5, 0.97
    F = Fonts()

    subj, isoc = [0], [1000]
    cells_out, marks_out, extract_out, artifacts_out, purity_out, iso_out = [], [], [], [], [], []
    edc_pat, edc_qc, disc_out, qc_ranges = [], [], [], []
    maps = {p: plate_map(p) for p in C.PANELS}

    for number in args.runs:
        run = T.build_run(number, rng, subj, isoc)
        upd_iso = T.make_update(run, rng)
        superseded = T.final_sheets(run)
        rdir = out / "raw" / f"Run #{number}"
        (rdir / "Purity plates").mkdir(parents=True, exist_ok=True)

        # ---------------------------------------------------------------- worksheets
        files = [("original", f"Run {number} worksheets {run.plan['file_date']}.pdf", run.isolates)]
        if upd_iso:
            files.append(("update", f"Run {number} update {run.plan['update']['file_date']}.pdf", [upd_iso]))
        page_of = {}
        for version, fname, isos in files:
            pages = []
            for iso in isos:
                page_of[(version, iso.iso_no)] = len(pages) + 1
                pages += Sheet(run, iso, version, writers, rng, F).pages()
            write_pdf(pages, rdir / fname)
            for iso in isos:
                for c in run.cells:
                    if c.pos not in iso.positions or c.sheet != version:
                        continue
                    mark = next(m for m in run.marks if (m.pos, m.panel, m.sheet) == (c.pos, c.panel, version))
                    action = T.expected_action(c, mark)
                    if version == "original" and (c.pos, c.panel) in superseded:
                        action = "superseded"
                    lo, hi = C.drug_range(c.lo)
                    row = dict(run=number, file=fname, page=page_of[(version, iso.iso_no)],
                               isolate_no=iso.iso_no, accession=iso.accession, organism=iso.organism,
                               scenario=iso.scenario if version == "original" else "typed",
                               position=c.pos, replicate=c.rep + 1, panel=c.panel, testcode=c.drug,
                               sheet_label=C.SHEET_LABELS[c.drug],
                               dilution_range=f"{C.fmt_conc(lo)} to {C.fmt_conc(hi)}",
                               sheet_value=c.value, struck_or_overwritten=c.printed, entry=c.mode,
                               ambiguity=c.ambiguity, do_not_send=c.dns, status=mark.status,
                               status_mark=mark.mark, expected_action=action,
                               expected_value=c.value if action == "extract" else "",
                               also_acceptable=T.also_acceptable(c, action))
                    cells_out.append(row)
                    if action == "extract":
                        extract_out.append({k: row[k] for k in ("run", "file", "isolate_no", "accession",
                                            "position", "panel", "testcode", "expected_value")})
                for m in run.marks:
                    if m.pos in iso.positions and m.sheet == version:
                        marks_out.append(dict(run=number, file=fname, isolate_no=iso.iso_no, position=m.pos,
                                              panel=m.panel, status=m.status, mark=m.mark,
                                              crossed_out=m.prior, recorded_by=m.recorded_by,
                                              colony_count=m.colony_count))

        # ---------------------------------------------------------------- plate images
        for iso in run.isolates:
            for pos in iso.positions:
                for panel in iso.panels:
                    reads = {c.drug: c.value for c in run.cells
                             if (c.pos, c.panel, c.sheet) == (pos, panel, "original")}
                    mark = next(m for m in run.marks if (m.pos, m.panel, m.sheet) == (pos, panel, "original"))
                    img, arts = render_bmd(panel, reads, rng, gc_ok=mark.status != "Repeat")
                    name = f"Run{number} Pos{pos:03d} Panel {panel} Isolate {iso.iso_no}.jpg"
                    img.save(rdir / name, quality=86, optimize=True)
                    for a in arts:
                        artifacts_out.append(dict(run=number, image=name, position=pos, panel=panel, **a))
            if not iso.is_qc:
                img, t = render_purity(iso, number, writers[C.STAFF[0][0]], marker, rng)
                name = f"{C.STUDY}-{iso.accession}-PP.jpg"
                img.save(rdir / "Purity plates" / name, quality=84, optimize=True)
                for p in t["plates"]:
                    purity_out.append(dict(run=number, image=name, accession=iso.accession,
                                           organism=iso.organism, **p))
            else:
                for (panel, drug), (a, b) in iso.qc_range.items():
                    lo = dict(C.PANELS[panel])[drug]
                    qc_ranges.append(dict(strain=iso.iso_no, panel=panel, testcode=drug,
                                          low=C.offset_to_result(lo, a), high=C.offset_to_result(lo, b)))
            iso_out.append(dict(run=number, isolate_no=iso.iso_no, accession=iso.accession, subject=iso.subject,
                                organism=iso.organism, family=iso.family, is_qc=iso.is_qc,
                                positions=" ".join(map(str, iso.positions)), panels=" ".join(iso.panels),
                                worksheet_scenario=iso.scenario, purity=iso.purity))

        # ---------------------------------------------------------------- EDC export
        pat, qc = _edc_rows(run, superseded)
        pat, d1 = _seed_discrepancies(pat, run, rng, patients=True)
        qc, d2 = _seed_discrepancies(qc, run, rng, patients=False)
        edc_pat += pat
        edc_qc += qc
        disc_out += d1 + d2

    # dedupe QC ranges (QC strains repeat across runs)
    seen, qcr = set(), []
    for r in qc_ranges:
        k = (r["strain"], r["panel"], r["testcode"])
        if k not in seen:
            seen.add(k)
            qcr.append(r)

    ak = out / "answer_key"
    write_csv(out / "edc" / "edc_export_patients_03dec2026.csv", edc_pat, EDC_COLS)
    write_csv(out / "edc" / "edc_export_qc_03dec2026.csv", edc_qc, EDC_COLS)
    write_csv(ak / "isolates.csv", iso_out)
    write_csv(ak / "worksheet_cells.csv", cells_out)
    write_csv(ak / "panel_status.csv", marks_out)
    write_csv(ak / "expected_extraction.csv", extract_out)
    write_csv(ak / "edc_discrepancies.csv", disc_out)
    write_csv(ak / "plate_artifacts.csv", artifacts_out,
              ["run", "image", "position", "panel", "drug", "well", "type"])
    write_csv(ak / "purity_truth.csv", purity_out)
    ref = out / "reference"
    write_csv(ref / "qc_ranges.csv", qcr)
    ref.mkdir(parents=True, exist_ok=True)
    (ref / "plate_maps.json").write_text(json.dumps(maps, indent=1), encoding="utf-8")
    print(f"cells {len(cells_out)}, extract {len(extract_out)}, review "
          f"{sum(r['expected_action'] == 'review' for r in cells_out)}, discrepancies {len(disc_out)}, "
          f"plate artifacts {len(artifacts_out)}, purity photos {len({p['image'] for p in purity_out})}")


def _edc_rows(run, superseded):
    """What data entry would have keyed: final approved, not-DNS values (incl. ones a reader
    would flag, since the person keying knew the intended value)."""
    pat, qc = [], []
    by_pos = {p: i for i in run.isolates for p in i.positions}
    for c in run.cells:
        final_version = "update" if (c.pos, c.panel) in superseded else "original"
        if c.sheet != final_version:
            continue
        mark = next(m for m in run.marks if (m.pos, m.panel, m.sheet) == (c.pos, c.panel, c.sheet))
        if mark.status != "Approved" or c.dns:
            continue
        iso = by_pos[c.pos]
        row = dict(STUDYID=C.STUDY, REFLABISOLATENO=iso.iso_no, SPECID=iso.accession or iso.iso_no,
                   SUBJECT=iso.subject, ORGANISM=iso.organism, PANELNAME=c.panel, RUNNUMBER=run.number,
                   RUNPOSITION=c.pos, TESTCODE=c.drug, TESTDESC=C.DRUG_NAMES[c.drug],
                   TESTDATE=run.plan["test_date"], TESTRSLT=c.value, TESTUNIT="mg/L")
        (qc if iso.is_qc else pat).append(row)
    return pat, qc


def _seed_discrepancies(rows, run, rng, patients):
    plan = ([("one_dilution_off", 2), ("qualifier_dropped", 1), ("missing_result", 1),
             ("drug_swap", 1), ("reported_dns", 1), ("reported_not_approved", 1)]
            if patients else [("one_dilution_off", 1)])
    out, log = list(rows), []
    lo_of = {(p, d): lo for p, ds in C.PANELS.items() for d, lo in ds}

    def rec(kind, r, ws, edc):
        log.append(dict(run=run.number, position=r["RUNPOSITION"], panel=r["PANELNAME"], testcode=r["TESTCODE"],
                        type=kind, worksheet_value=ws, edc_value=edc))

    touched = set()
    for kind, n in plan:
        for _ in range(n):
            if kind in ("reported_dns", "reported_not_approved"):
                pool = [c for c in run.cells if c.sheet == "original" and c.rep >= 0]
                by_pos = {p: i for i in run.isolates for p in i.positions}
                if kind == "reported_dns":
                    ok = {(m.pos, m.panel) for m in run.marks if m.sheet == "original" and m.status == "Approved"}
                    pool = [c for c in pool if c.dns and not by_pos[c.pos].is_qc and (c.pos, c.panel) in ok]
                else:
                    bad = {(m.pos, m.panel) for m in run.marks if m.sheet == "original"
                           and m.status in ("Repeat", "Do Not Transfer")}
                    sup = T.final_sheets(run)
                    pool = [c for c in pool if (c.pos, c.panel) in bad and (c.pos, c.panel) not in sup]
                if not pool:
                    continue
                c = rng.choice(pool)
                iso = by_pos[c.pos]
                r = dict(STUDYID=C.STUDY, REFLABISOLATENO=iso.iso_no, SPECID=iso.accession, SUBJECT=iso.subject,
                         ORGANISM=iso.organism, PANELNAME=c.panel, RUNNUMBER=run.number, RUNPOSITION=c.pos,
                         TESTCODE=c.drug, TESTDESC=C.DRUG_NAMES[c.drug], TESTDATE=run.plan["test_date"],
                         TESTRSLT=c.value, TESTUNIT="mg/L")
                out.append(r)
                rec(kind, r, c.value + (" (Do Not Send)" if kind == "reported_dns" else " (not approved)"), c.value)
                continue
            cand = [i for i, r in enumerate(out) if i not in touched]
            if kind == "qualifier_dropped":
                cand = [i for i in cand if out[i]["TESTRSLT"][0] in "<>"]
            elif kind == "one_dilution_off":
                cand = [i for i in cand if out[i]["TESTRSLT"][0].isdigit()]
            if not cand:
                continue
            i = rng.choice(cand)
            r = out[i]
            ws = r["TESTRSLT"]
            if kind == "one_dilution_off":
                lo = lo_of[(r["PANELNAME"], r["TESTCODE"])]
                k = C.result_to_offset(lo, ws)
                r["TESTRSLT"] = C.offset_to_result(lo, k + (1 if k < 7 else -1))
                rec(kind, r, ws, r["TESTRSLT"])
            elif kind == "qualifier_dropped":
                r["TESTRSLT"] = ws.lstrip("<=>")
                rec(kind, r, ws, r["TESTRSLT"])
            elif kind == "missing_result":
                rec(kind, r, ws, "")
                out[i] = None
            elif kind == "drug_swap":
                j = next((j for j in cand if j != i and out[j] and out[j]["RUNPOSITION"] == r["RUNPOSITION"]
                          and out[j]["PANELNAME"] == r["PANELNAME"] and out[j]["TESTRSLT"] != ws), None)
                if j is None:
                    continue
                o = out[j]
                ows = o["TESTRSLT"]
                r["TESTRSLT"], o["TESTRSLT"] = ows, ws
                rec(kind, r, ws, ows)
                rec(kind, o, ows, ws)
                touched.add(j)
            touched.add(i)
    return [r for r in out if r], log


if __name__ == "__main__":
    main()
