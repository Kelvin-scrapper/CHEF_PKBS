"""
CHEF_PKBS main — orchestrates scraper → mapper → output files.

Outputs (relative to CHEF_PKBS/):
  output/CHEF_PKBS_DATA_YYYYMMDD.xlsx
  output/CHEF_PKBS_META_YYYYMMDD.xlsx
  output/CHEF_PKBS_YYYYMMDD.ZIP

Usage:
  cd CHEF_PKBS
  python main.py
"""

import os
import zipfile
from datetime import datetime, timezone

import openpyxl
import pandas as pd

import scraper
import mapper

OUTPUT_DIR = "output"
DOWNLOADS_DIR = "downloads"
OUTPUT_PREFIX = "CHEF_PKBS"


def _datestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d")


def _apply_number_format(filepath: str) -> None:
    wb = openpyxl.load_workbook(filepath)
    ws = wb.active
    for row in ws.iter_rows(min_row=3, min_col=2):
        for cell in row:
            if isinstance(cell.value, (int, float)):
                cell.number_format = "#,##0.##"
    wb.save(filepath)


def _save_data(df: pd.DataFrame, datestamp: str) -> str:
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    path = os.path.join(OUTPUT_DIR, f"{OUTPUT_PREFIX}_DATA_{datestamp}.xlsx")
    df.to_excel(path, index=False, header=False)
    _apply_number_format(path)
    print(f"[main] Saved DATA -> {path}")
    return path


def _save_metadata(datestamp: str) -> str:
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    path = os.path.join(OUTPUT_DIR, f"{OUTPUT_PREFIX}_META_{datestamp}.xlsx")
    rows = mapper.build_metadata_rows()
    pd.DataFrame(rows).to_excel(path, index=False)
    print(f"[main] Saved META -> {path}")
    return path


def _create_zip(data_path: str, meta_path: str, datestamp: str) -> str:
    zip_path = os.path.join(OUTPUT_DIR, f"{OUTPUT_PREFIX}_{datestamp}.ZIP")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.write(data_path, os.path.basename(data_path))
        zf.write(meta_path, os.path.basename(meta_path))
    print(f"[main] Created ZIP -> {zip_path}")
    return zip_path


def scrape() -> None:
    datestamp = _datestamp()

    raw_df = scraper.fetch_data(DOWNLOADS_DIR)
    output_df = mapper.map_to_output(raw_df)

    data_path = _save_data(output_df, datestamp)
    meta_path = _save_metadata(datestamp)
    _create_zip(data_path, meta_path, datestamp)

    print("[main] Done.")


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="CHEF_PKBS data pipeline")
    parser.add_argument("--all", action="store_true", help="Backfill all available years")
    args = parser.parse_args()

    if args.all:
        _backfill_all()
    else:
        scrape()


def _backfill_all() -> None:
    """Download every available annual report and compile all years into one DATA file."""
    import requests
    from bs4 import BeautifulSoup
    import pdfplumber

    os.makedirs(DOWNLOADS_DIR, exist_ok=True)
    os.makedirs(OUTPUT_DIR, exist_ok=True)

    headers = {"User-Agent": "Mozilla/5.0"}
    r = requests.get(scraper.PAGE_URL, headers=headers, timeout=30)
    soup = BeautifulSoup(r.text, "html.parser")

    # Collect all Geschäftsbericht PDF links labelled with a year
    report_links: dict[str, str] = {}
    for a in soup.find_all("a", href=True):
        href = a["href"]
        text = a.get_text(strip=True)
        if (
            re.match(r"^\d{4}$", text)
            and "Geschaeftsbericht" in href
            and href.endswith(".pdf")
        ):
            url = href if href.startswith("http") else "https://www.pkbs.ch" + href
            report_links[text] = url

    import re
    all_raw_dfs: list[pd.DataFrame] = []
    for year_label in sorted(report_links, reverse=True):
        url = report_links[year_label]
        fname = os.path.basename(url.split("?")[0])
        fpath = os.path.join(DOWNLOADS_DIR, fname)
        if not os.path.exists(fpath):
            try:
                r2 = requests.get(url, headers=headers, timeout=120)
                r2.raise_for_status()
                with open(fpath, "wb") as f:
                    f.write(r2.content)
                print(f"[backfill] Downloaded {year_label}: {fname}")
            except Exception as e:
                print(f"[backfill] SKIP {year_label}: {e}")
                continue
        else:
            print(f"[backfill] Cached {year_label}: {fname}")

        try:
            with pdfplumber.open(fpath) as pdf:
                pages_text = [p.extract_text() or "" for p in pdf.pages]
            years, totals = scraper._parse_total_assets(pages_text)
            alloc_rows = scraper._parse_alloc_table(pages_text, years)
            data = [
                ["YEARS", None, years[0], years[1]],
                ["TOTAL_ASSETS", None, totals[0], totals[1]],
            ] + [[lb, tgt, ay1, ay2] for lb, tgt, ay1, ay2 in alloc_rows]
            all_raw_dfs.append(pd.DataFrame(data))
        except Exception as e:
            print(f"[backfill] Parse error for {year_label}: {e}")

    if not all_raw_dfs:
        print("[backfill] No data extracted.")
        return

    # Combine: one output row per unique year
    seen_years: set[str] = set()
    combined_rows: list[list] = []
    for raw_df in all_raw_dfs:
        out_df = mapper.map_to_output(raw_df)
        for row_idx in range(2, len(out_df)):
            period = str(out_df.iat[row_idx, 0])
            if period not in seen_years:
                seen_years.add(period)
                combined_rows.append(list(out_df.iloc[row_idx]))

    combined_rows.sort(key=lambda r: str(r[0]))

    from mapper import COLUMN_HEADERS
    full_df = pd.DataFrame(
        [COLUMN_HEADERS["codes"], COLUMN_HEADERS["descriptions"]] + combined_rows
    )

    datestamp = _datestamp()
    data_path = _save_data(full_df, datestamp)
    meta_path = _save_metadata(datestamp)
    _create_zip(data_path, meta_path, datestamp)
    print(f"[backfill] Done. {len(combined_rows)} years compiled.")


if __name__ == "__main__":
    main()
