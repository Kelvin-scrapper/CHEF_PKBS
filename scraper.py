"""
CHEF_PKBS scraper — Pensionskasse Basel-Stadt annual report
Source: https://www.pkbs.ch/de/ueber-uns/downloads/
Table: Anlagestruktur und Anlagestrategie jeweils in Prozenten des Gesamtvermögens (page ~40)
Total assets: Darstellung gemäss Anlagereglement section (page ~39)

Returns a raw DataFrame (header=None) with layout:
  Row 0: ['YEARS',        None, year1,  year2 ]   e.g. ['YEARS', None, '2025', '2024']
  Row 1: ['TOTAL_ASSETS', None, total1, total2]   e.g. total CHF amounts
  Row 2+: [german_label, target_pct, actual_year1, actual_year2]
"""

import os
import re
import requests
import pandas as pd
from bs4 import BeautifulSoup

PAGE_URL = "https://www.pkbs.ch/de/ueber-uns/downloads/"
_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

# German labels present in table rows (skip these subtotal/total rows)
_SKIP_LABELS = {
    "Nominalwerte", "Sachwerte", "Total",
    "Fremdwährungen",  # Fremdwährungen
    "Anlagekategorien", "per 31.12",
}


def _find_latest_report_url(html: str) -> str:
    """Return the URL for the most recent Geschäftsbericht PDF."""
    soup = BeautifulSoup(html, "html.parser")
    for a in soup.find_all("a", href=True):
        href = a["href"]
        text = a.get_text(strip=True)
        # Links labelled with a 4-digit year pointing to Geschäftsbericht PDFs
        if (
            re.match(r"^\d{4}$", text)
            and "Geschaeftsbericht" in href
            and href.endswith(".pdf")
        ):
            return href if href.startswith("http") else "https://www.pkbs.ch" + href
    raise RuntimeError("Could not find annual report PDF link on downloads page")


def _parse_total_assets(pages_text: list[str]) -> tuple[list[str], list[int]]:
    """
    Scan pages for section '6.4.1 Darstellung gemäss Anlagereglement'.
    Returns ([year1, year2], [total1, total2]).
    Numbers in PDF use U+2019 (') as thousands separator.
    """
    for text in pages_text:
        if "Anlagereglement" not in text:
            continue
        lines = text.split("\n")
        years: list[str] = []
        for line in lines:
            # Header line contains both years: "Anlagekategorien per 31.12. 2025 2024 ..."
            if "Anlagekategorien" in line and "per 31.12" in line:
                years = re.findall(r"\b(20\d{2})\b", line)
            # Total assets line: "Total 16'711'386'737 15'528'975'506 ..."
            if years and re.match(r"^Total\s+[\d’]+\s+[\d’]+", line):
                nums = re.findall(r"[\d’]+", line)
                # Skip "Total" itself; first two numeric tokens are the assets
                totals = [int(n.replace("’", "")) for n in nums if len(n) > 3]
                if len(totals) >= 2 and len(years) >= 2:
                    return years[:2], totals[:2]
    raise RuntimeError("Could not find total assets table in PDF")


def _parse_alloc_table(pages_text: list[str], years: list[str]) -> list[tuple]:
    """
    Find 'Anlagestruktur' allocation table.
    Returns list of (label, target_pct, actual_year1, actual_year2).
    """
    for text in pages_text:
        if "Anlagestruktur" not in text or "Neutrale Strategie" not in text:
            continue
        rows = []
        for line in text.split("\n"):
            # Extract all X.X% values from the line
            pcts = re.findall(r"(\d+\.?\d*)%", line)
            if len(pcts) < 3:
                continue
            # Label is everything before the first percentage
            label_match = re.match(r"^(.+?)\s+\d+\.?\d*%", line)
            if not label_match:
                continue
            label = label_match.group(1).strip()
            if label in _SKIP_LABELS:
                continue
            target = float(pcts[0])
            actual_y1 = float(pcts[-2])
            actual_y2 = float(pcts[-1])
            rows.append((label, target, actual_y1, actual_y2))
        if rows:
            return rows
    raise RuntimeError("Could not find allocation table in PDF")


def fetch_data(downloads_dir: str = "downloads") -> pd.DataFrame:
    """
    Fetch the latest PKBS annual report PDF, extract investment allocation table.

    Returns raw DataFrame (header=None):
      Row 0: ['YEARS',        None, year1,  year2 ]
      Row 1: ['TOTAL_ASSETS', None, total1, total2]
      Row 2+: [german_label, target_pct, actual_year1, actual_year2]
    """
    import pdfplumber

    os.makedirs(downloads_dir, exist_ok=True)

    # 1 — find latest annual report link
    r = requests.get(PAGE_URL, headers=_HEADERS, timeout=30)
    r.raise_for_status()
    pdf_url = _find_latest_report_url(r.text)
    print(f"[scraper] Found PDF: {pdf_url}")

    # 2 — download PDF
    pdf_filename = os.path.basename(pdf_url.split("?")[0])
    pdf_path = os.path.join(downloads_dir, pdf_filename)
    if not os.path.exists(pdf_path):
        r2 = requests.get(pdf_url, headers=_HEADERS, timeout=120)
        r2.raise_for_status()
        with open(pdf_path, "wb") as f:
            f.write(r2.content)
        print(f"[scraper] Downloaded {pdf_path} ({len(r2.content):,} bytes)")
    else:
        print(f"[scraper] Using cached {pdf_path}")

    # 3 — extract text from all pages
    with pdfplumber.open(pdf_path) as pdf:
        pages_text = [p.extract_text() or "" for p in pdf.pages]

    # 4 — parse total assets (year labels come from this section)
    years, totals = _parse_total_assets(pages_text)
    print(f"[scraper] Years: {years}, Totals: {totals}")

    # 5 — parse allocation table
    alloc_rows = _parse_alloc_table(pages_text, years)
    print(f"[scraper] Found {len(alloc_rows)} allocation rows")

    # 6 — assemble raw DataFrame
    data = [
        ["YEARS", None, years[0], years[1]],
        ["TOTAL_ASSETS", None, totals[0], totals[1]],
    ]
    for label, target, actual_y1, actual_y2 in alloc_rows:
        data.append([label, target, actual_y1, actual_y2])

    return pd.DataFrame(data)


if __name__ == "__main__":
    df = fetch_data()
    print(df.to_string())
