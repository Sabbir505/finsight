"""SEC EDGAR data acquisition.

Respects the SEC fair-access policy: descriptive User-Agent and a request
throttle well below 10 requests/second.
"""

from __future__ import annotations

import json
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .. import config

LAST_REQUEST_TS = 0.0
MIN_INTERVAL_S = 0.25


class EdgarError(RuntimeError):
    pass


def _request(url: str, timeout: int = 60) -> bytes:
    global LAST_REQUEST_TS
    wait = MIN_INTERVAL_S - (time.time() - LAST_REQUEST_TS)
    if wait > 0:
        time.sleep(wait)
    req = urllib.request.Request(url, headers={
        "User-Agent": config.SEC_USER_AGENT,
        "Accept-Encoding": "gzip, deflate",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read()
            if resp.headers.get("Content-Encoding") == "gzip":
                import gzip
                data = gzip.decompress(data)
            LAST_REQUEST_TS = time.time()
            return data
    except Exception as exc:  # noqa: BLE001 - surface a consistent error
        raise EdgarError(f"SEC request failed for {url}: {exc}") from exc


def _get_json(url: str) -> dict:
    return json.loads(_request(url).decode("utf-8"))


def ticker_to_cik(ticker: str) -> str:
    data = _get_json("https://www.sec.gov/files/company_tickers.json")
    ticker = ticker.upper()
    for entry in data.values():
        if entry["ticker"].upper() == ticker:
            return str(entry["cik_str"]).zfill(10)
    raise EdgarError(f"ticker {ticker} not found in SEC company_tickers.json")


def fetch_submissions(cik: str) -> dict:
    return _get_json(config.SEC_SUBMISSIONS_URL.format(cik=cik.zfill(10)))


def fetch_company_facts(cik: str) -> dict:
    return _get_json(config.SEC_COMPANY_FACTS_URL.format(cik=cik.zfill(10)))


@dataclass
class FilingRef:
    accession: str
    form: str
    filing_date: str
    report_date: str
    primary_document: str
    fiscal_year: int | None
    fiscal_period: str | None
    is_amendment: bool

    @property
    def accession_nodash(self) -> str:
        return self.accession.replace("-", "")

    def url(self, cik: str) -> str:
        return config.SEC_ARCHIVES_BASE.format(
            cik=cik.lstrip("0"),
            accession_nodash=self.accession_nodash,
            filename=self.primary_document,
        )


def _rows_from_block(block: dict) -> list[dict]:
    keys = ["accessionNumber", "form", "filingDate", "reportDate", "primaryDocument"]
    if not all(k in block for k in keys):
        return []
    return [dict(zip(keys, values)) for values in zip(*(block[k] for k in keys))]


def all_filing_rows(submissions: dict) -> list[dict]:
    """Recent filings plus the older paginated submissions files."""
    filings = submissions.get("filings", {})
    rows = _rows_from_block(filings.get("recent", {}))
    for file_info in filings.get("files", []):
        name = file_info.get("name")
        if not name:
            continue
        rows.extend(_rows_from_block(_get_json(f"https://data.sec.gov/submissions/{name}")))
    return rows


def fiscal_year_from_report_date(report_date: str) -> int | None:
    """Fiscal year of a filing.

    For companies with a non-calendar fiscal year (NVIDIA ends late January)
    the fiscal year is named after the calendar year in which it ends, which
    is the year of the report date.
    """
    if report_date and len(report_date) >= 4 and report_date[:4].isdigit():
        return int(report_date[:4])
    return None


def list_filings(submissions: dict, forms: tuple[str, ...] = ("10-K",)) -> list[FilingRef]:
    """Flatten the submissions JSON into FilingRef objects, newest first."""
    refs: list[FilingRef] = []
    for row in all_filing_rows(submissions):
        form = row["form"]
        base_form = form.replace("/A", "")
        if base_form not in forms:
            continue
        report_date = row.get("reportDate") or ""
        refs.append(FilingRef(
            accession=row["accessionNumber"],
            form=form,
            filing_date=row["filingDate"],
            report_date=report_date,
            primary_document=row["primaryDocument"],
            fiscal_year=fiscal_year_from_report_date(report_date),
            fiscal_period="FY" if base_form == "10-K" else None,
            is_amendment=form.endswith("/A"),
        ))
    refs.sort(key=lambda r: r.filing_date, reverse=True)
    return refs


def download_filing(ref: FilingRef, cik: str, dest_dir: Path) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    url = ref.url(cik)
    suffix = Path(ref.primary_document).suffix or ".htm"
    dest = dest_dir / f"{ref.form.replace('/', '-')}_{ref.filing_date}_{ref.accession_nodash}{suffix}"
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    data = _request(url)
    dest.write_bytes(data)
    return dest


def select_annual_filings(refs: list[FilingRef], max_years: int = 10) -> list[FilingRef]:
    """One 10-K per fiscal year (latest filing wins), newest max_years."""
    by_year: dict[int, FilingRef] = {}
    for ref in refs:
        year = ref.fiscal_year
        if year is None and ref.report_date:
            year = int(ref.report_date[:4])
        if year is None:
            continue
        current = by_year.get(year)
        if current is None or ref.filing_date > current.filing_date:
            by_year[year] = ref
    ordered = [by_year[y] for y in sorted(by_year, reverse=True)][:max_years]
    ordered.sort(key=lambda r: r.fiscal_year or 0)
    return ordered
