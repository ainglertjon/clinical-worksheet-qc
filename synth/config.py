"""Fixed vocabulary for the synthetic study.

Everything here is invented for demonstration. Drug names and ATCC quality-control
strain numbers are public; dilution ranges, interpretive categories and QC targets
are illustrative only and must not be used for clinical interpretation.
"""

STUDY = "DEMO-PNEU-01"
SITE = "S01"
LAB = "Synthetic Reference Laboratory"
FOOTER = "Synthetic Reference Laboratory  |  SYNTHETIC DATA - NOT FOR CLINICAL USE"

# Two-fold dilution series (mg/L) used for every drug.
SERIES = [0.008, 0.015, 0.03, 0.06, 0.12, 0.25, 0.5, 1, 2, 4, 8, 16, 32, 64, 128, 256, 512]
WELLS_PER_DRUG = 8  # rows A..H of one plate column, A = highest concentration

DRUG_NAMES = {
    "AMK": "Amikacin", "CAZ": "Ceftazidime", "CRO": "Ceftriaxone", "FEP": "Cefepime",
    "MEM": "Meropenem", "CIP": "Ciprofloxacin", "LVX": "Levofloxacin", "GEN": "Gentamicin",
    "TZP": "Piperacillin-tazobactam", "SXT": "Trimethoprim-sulfamethoxazole", "TOB": "Tobramycin",
    "CZA": "Ceftazidime-avibactam", "C/T": "Ceftolozane-tazobactam", "ATM": "Aztreonam",
    "IPM": "Imipenem", "MIN": "Minocycline", "CST": "Colistin", "AMC": "Amoxicillin-clavulanate",
    "ETP": "Ertapenem", "FOX": "Cefoxitin", "TGC": "Tigecycline", "OXA": "Oxacillin",
    "VAN": "Vancomycin", "LZD": "Linezolid", "DAP": "Daptomycin", "CLI": "Clindamycin",
    "ERY": "Erythromycin", "TET": "Tetracycline",
}

# Worksheet label for each drug (short forms like the ones techs print on sheets).
SHEET_LABELS = {
    "AMK": "Amikacin", "CAZ": "Ceftazidime", "CRO": "Ceftriaxone", "FEP": "Cefepime",
    "MEM": "Meropenem", "CIP": "Ciprofloxacin", "LVX": "Levofloxacin", "GEN": "Gentamicin",
    "TZP": "PipTazo", "SXT": "TrimSulfa", "TOB": "Tobramycin", "CZA": "CeftazAvi",
    "C/T": "CeftolTazo", "ATM": "Aztreonam", "IPM": "Imipenem", "MIN": "Minocycline",
    "CST": "Colistin", "AMC": "AmoxClav", "ETP": "Ertapenem", "FOX": "Cefoxitin",
    "TGC": "Tigecycline", "OXA": "Oxacillin", "VAN": "Vancomycin", "LZD": "Linezolid",
    "DAP": "Daptomycin", "CLI": "Clindamycin", "ERY": "Erythromycin", "TET": "Tetracycline",
}

# Panel -> list of (drug code, lowest concentration). Each drug spans 8 wells,
# so the top of the range is SERIES[index(lo) + 7]. Column order on the plate
# follows list order (columns 1..11); column 12 holds the controls.
PANELS = {
    "DEMO-GN-A": [("AMK", 0.5), ("CAZ", 0.25), ("CRO", 0.06), ("FEP", 0.06), ("MEM", 0.015),
                  ("CIP", 0.015), ("LVX", 0.03), ("GEN", 0.12), ("TZP", 1), ("SXT", 0.12),
                  ("TOB", 0.12)],
    "DEMO-GN-B": [("CZA", 0.06), ("C/T", 0.12), ("ATM", 0.12), ("IPM", 0.06), ("MIN", 0.12),
                  ("CST", 0.12), ("AMC", 0.5), ("ETP", 0.008), ("FOX", 0.5), ("TGC", 0.03),
                  ("TOB", 0.12)],
    "DEMO-GP-A": [("OXA", 0.06), ("VAN", 0.12), ("LZD", 0.25), ("DAP", 0.06), ("CLI", 0.03),
                  ("ERY", 0.06), ("SXT", 0.06), ("TET", 0.25), ("MIN", 0.06), ("GEN", 0.12),
                  ("LVX", 0.03)],
}
CONTROL_WELLS = {"NC": "A12", "GC": "B12"}  # C12..H12 are empty (no broth)

ORGANISMS = {
    # name: (family, panels, resistance probability per drug, colony look)
    "Escherichia coli": ("Enterobacterales", ["DEMO-GN-A", "DEMO-GN-B"], 0.15, "grey"),
    "Klebsiella pneumoniae": ("Enterobacterales", ["DEMO-GN-A", "DEMO-GN-B"], 0.25, "mucoid"),
    "Enterobacter cloacae complex": ("Enterobacterales", ["DEMO-GN-A", "DEMO-GN-B"], 0.2, "grey"),
    "Pseudomonas aeruginosa": ("Pseudomonas", ["DEMO-GN-A", "DEMO-GN-B"], 0.25, "metallic"),
    "Acinetobacter baumannii complex": ("Acinetobacter", ["DEMO-GN-A", "DEMO-GN-B"], 0.4, "white"),
    "Staphylococcus aureus": ("Staph", ["DEMO-GP-A"], 0.2, "golden"),
}

# Public ATCC QC strains. "target" is the offset (0 = <=lowest well, 8 = >highest)
# used to make QC reads land mid-range; ranges are target +/- 1 well (illustrative).
QC_STRAINS = {
    "ATCC-25922": ("Escherichia coli", ["DEMO-GN-A", "DEMO-GN-B"]),
    "ATCC-27853": ("Pseudomonas aeruginosa", ["DEMO-GN-A", "DEMO-GN-B"]),
    "ATCC-29213": ("Staphylococcus aureus", ["DEMO-GP-A"]),
}

# Fictional staff. Initials are used for good-documentation-practice corrections.
STAFF = [
    ("Avery Morgan", "AM"), ("Priya Natarajan", "PN"), ("Mateo Alvarez", "MA"),
    ("Hannah Okafor", "HO"), ("Jun Watanabe", "JW"), ("Leah Brennan", "LB"),
]
DIRECTOR = ("Dana Whitfield", "DW")

STATUS_OPTIONS = ["Approved", "Repeat", "Do Not Transfer"]


def lo_index(lo):
    return SERIES.index(lo)


def drug_range(lo):
    i = lo_index(lo)
    return SERIES[i], SERIES[i + WELLS_PER_DRUG - 1]


def fmt_conc(v):
    return str(int(v)) if v >= 1 else f"{v:g}"


def offset_to_result(lo, k):
    """k = 0 -> '<=lo'; 1..7 -> MIC at well k; 8 -> '>hi'."""
    i = lo_index(lo)
    if k <= 0:
        return "<=" + fmt_conc(SERIES[i])
    if k >= WELLS_PER_DRUG:
        return ">" + fmt_conc(SERIES[i + WELLS_PER_DRUG - 1])
    return fmt_conc(SERIES[i + k])


def result_to_offset(lo, result):
    i = lo_index(lo)
    if result.startswith("<="):
        return 0
    if result.startswith(">"):
        return WELLS_PER_DRUG
    return SERIES.index(float(result)) - i


def interp(k):
    """Illustrative S/I/R category from the well offset (not real breakpoints)."""
    return "S" if k <= 3 else ("I" if k == 4 else "R")
