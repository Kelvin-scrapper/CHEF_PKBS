"""
CHEF_PKBS mapper — transforms raw scraper DataFrame to AfricaAI 2-header-row format.

Raw DataFrame layout (from scraper.py):
  Row 0: ['YEARS',        None, year1_str,  year2_str ]   e.g. '2025', '2024'
  Row 1: ['TOTAL_ASSETS', None, total1_int, total2_int]   CHF amounts
  Row 2+: [german_label, target_pct, actual_year1, actual_year2]
    - german_label: e.g. 'Liquidität', 'Obligationen', 'Aktien Inland', ...
    - target_pct: Neutrale Strategie % (current year strategy, applied to all output rows)
    - actual_year1: actual allocation % for year1
    - actual_year2: actual allocation % for year2

Output: one row per year (year1 first, then year2), 2 header rows, 35 series columns.

German label → series mapping:
  Liquidität                           → Cash
  Obligationen                         → DomesticBondsLocalFX (ForeignBonds always None)
  Hypotheken                           → Mortgages
  Darlehen                             → Loans
  Wandelanleihen                       → ConvertibleBonds
  Aktien Inland                        → DomesticEquities   (Equities = Inland + Ausland)
  Aktien Ausland                       → ForeignEquities
  Immobilien Inland                    → DomesticRealEstate  (RealEstate = Inland + Ausland)
  Immobilien Ausland                   → ForeignRealEstate
  Gold                                 → Commodities
  Insurance Linked Securities          → Insurance
  Private Equity und Infrastruktur...  → PrivateEquity
  (Alternatives, CollateralizedLoans, ForeignBonds → None — not present in current reports)
"""

import json
import os
import pandas as pd

with open(os.path.join(os.path.dirname(__file__), "headers.json")) as f:
    COLUMN_HEADERS = json.load(f)

# Map German label (normalised lowercase, spaces stripped) → internal series key
_LABEL_MAP = {
    "liquidität": "cash",
    "obligationen": "domesticbondslocalfx",
    "hypotheken": "mortgages",
    "darlehen": "loans",
    "wandelanleihen": "convertiblebonds",
    "aktien inland": "domesticequities",
    "aktien ausland": "foreignequities",
    "immobilien inland": "domesticrealestate",
    "immobilien ausland": "foreignrealestate",
    "gold": "commodities",
    "insurance linked securities": "insurance",
}

# Private Equity row label contains trailing text — match by prefix
_PRIVATE_EQUITY_PREFIX = "private equity"


def _norm(label: str) -> str:
    return label.lower().strip()


def _parse_value(raw) -> float | None:
    if raw is None:
        return None
    try:
        return float(raw)
    except (ValueError, TypeError):
        return None


def map_to_output(raw_df: pd.DataFrame) -> pd.DataFrame:
    """
    Transform the raw scraper DataFrame into the AfricaAI 2-header-row format.
    Row 0 → series codes, Row 1 → descriptions, Rows 2+ → data.
    """
    # Read metadata rows
    years = [str(raw_df.iat[0, 2]), str(raw_df.iat[0, 3])]
    totals = [_parse_value(raw_df.iat[1, 2]), _parse_value(raw_df.iat[1, 3])]

    # Build per-series lookup: key → (target, actual_year1, actual_year2)
    series_data: dict[str, tuple] = {}
    for _, row in raw_df.iloc[2:].iterrows():
        label = str(row.iloc[0])
        target = _parse_value(row.iloc[1])
        act_y1 = _parse_value(row.iloc[2])
        act_y2 = _parse_value(row.iloc[3])

        key = _LABEL_MAP.get(_norm(label))
        if key is None and _norm(label).startswith(_PRIVATE_EQUITY_PREFIX):
            key = "privateequity"
        if key:
            series_data[key] = (target, act_y1, act_y2)

    def get(key, idx):
        """idx 0=target, 1=actual_y1, 2=actual_y2"""
        return series_data.get(key, (None, None, None))[idx]

    def compute_sum(k1, k2, idx):
        a, b = get(k1, idx), get(k2, idx)
        if a is not None and b is not None:
            return round(a + b, 4)
        return None

    def build_row(year_idx: int, period: str, total: float | None) -> list:
        i = year_idx          # 1=actual_y1, 2=actual_y2
        t = 0                 # target index (always from current year strategy)

        equities_tgt = compute_sum("domesticequities", "foreignequities", t)
        realestate_tgt = compute_sum("domesticrealestate", "foreignrealestate", t)
        equities_act = compute_sum("domesticequities", "foreignequities", i)
        realestate_act = compute_sum("domesticrealestate", "foreignrealestate", i)

        return [
            period,
            total,
            # --- TARGET ALLOCATIONS (17 series) ---
            get("cash", t),
            get("domesticbondslocalfx", t),
            None,                            # ForeignBonds — not in current reports
            get("mortgages", t),
            get("loans", t),
            get("convertiblebonds", t),
            equities_tgt,                    # Equities total (computed)
            get("domesticequities", t),
            get("foreignequities", t),
            realestate_tgt,                  # RealEstate total (computed)
            get("domesticrealestate", t),
            get("foreignrealestate", t),
            None,                            # Alternatives — not in current reports
            get("commodities", t),
            get("insurance", t),
            get("privateequity", t),
            None,                            # CollateralizedLoans — not in current reports
            # --- ACTUAL ALLOCATIONS (17 series) ---
            get("cash", i),
            get("domesticbondslocalfx", i),
            None,                            # ForeignBonds actual
            get("mortgages", i),
            get("loans", i),
            get("convertiblebonds", i),
            equities_act,                    # Equities actual (computed)
            get("domesticequities", i),
            get("foreignequities", i),
            realestate_act,                  # RealEstate actual (computed)
            get("domesticrealestate", i),
            get("foreignrealestate", i),
            None,                            # Alternatives actual
            get("commodities", i),
            get("insurance", i),
            get("privateequity", i),
            None,                            # CollateralizedLoans actual
        ]

    # Build output rows sorted ascending by year (oldest first, latest at bottom)
    data_rows = sorted(
        [
            build_row(1, years[0], totals[0]),
            build_row(2, years[1], totals[1]),
        ],
        key=lambda r: str(r[0]),
    )

    out = pd.DataFrame(
        [COLUMN_HEADERS["codes"], COLUMN_HEADERS["descriptions"]] + data_rows
    )
    return out


def build_metadata_rows() -> list[dict]:
    SOURCE_URL = PAGE_URL = "https://www.pkbs.ch/de/ueber-uns/downloads/"
    rows = []
    codes = COLUMN_HEADERS["codes"][1:]
    descs = COLUMN_HEADERS["descriptions"][1:]
    for code, desc in zip(codes, descs):
        unit = "CHF" if "LEVEL" in code else "%"
        rows.append({
            "CODE": code,
            "DESCRIPTION": desc,
            "FREQUENCY": "Annual",
            "UNIT": unit,
            "SOURCE_NAME": "Pensionskasse Basel-Stadt (PKBS)",
            "SOURCE_URL": SOURCE_URL,
            "DATASET": "CHEF_PKBS",
            "NEXT_RELEASE_DATE": "",
        })
    return rows
