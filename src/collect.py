from __future__ import annotations

import json
import logging
import math
import os
import random
import re
import sqlite3
from html.parser import HTMLParser
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from typing import Any
from urllib.parse import urlencode

from src.db import DATA_DIR, HttpClient, query_all

logger = logging.getLogger(__name__)

SAMPLE_SIZE = int(os.getenv("WG_SAMPLE_SIZE", "250"))
LOOKBACK_DAYS = int(os.getenv("WG_LOOKBACK_DAYS", "548"))
RANDOM_SEED = int(os.getenv("WG_RANDOM_SEED", "42"))
EFTS_SEARCH_URL = "https://efts.sec.gov/LATEST/search-index"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"
NY_REGISTRY_URL = "https://data.ny.gov/resource/n9v6-gdp6.json"
NA_VALUES = {"n/a", "na", "none", "-", "--", "null"}
ENTITY_TOKENS = {
    "llc", "l.l.c", "l.l.c.", "lp", "l.p", "l.p.", "inc", "corp", "ltd",
    "partners", "holdings", "fund", "trust", "gp", "capital", "ventures",
    "management", "advisors", "advisers",
}


def _text(node: ET.Element | None, path: str) -> str | None:
    if node is None:
        return None
    el = node.find(path)
    return el.text.strip() if el is not None and el.text and el.text.strip() else None


def _float_or_none(value: str | None) -> float | None:
    if value is None or value.lower() in {"indefinite", "none", "n/a", ""}:
        return None
    try:
        return float(value.replace(",", ""))
    except ValueError:
        return None


def _looks_like_entity(name: str, clarification: str | None = None) -> bool:
    words = {word.strip(".,()").lower() for word in name.split()}
    if ENTITY_TOKENS & words:
        return True
    if clarification and any(
        term in clarification.lower()
        for term in ("general partner", "serves as the gp", "managing member", "investment adviser")
    ):
        return True
    return False


def parse_form_d_xml(xml_text: str, *, accession_number: str, filing_date: str,
                     form_type: str = "D",) -> dict[str, Any]:
    """Parse SEC Form D XML into normalized issuer, filing, and person dicts."""
    root = ET.fromstring(xml_text)
    issuer = root.find("primaryIssuer")
    offering = root.find("offeringData")
    address = issuer.find("issuerAddress") if issuer is not None else None

    exemptions = [
        item.text.strip()
        for item in (offering.findall("federalExemptionsExclusions/item") if offering is not None else [])
        if item.text and item.text.strip()
    ]

    persons: list[dict[str, Any]] = []
    for related in root.findall("relatedPersonsList/relatedPersonInfo"):
        parts = [
            _text(related, "relatedPersonName/firstName"),
            _text(related, "relatedPersonName/middleName"),
            _text(related, "relatedPersonName/lastName"),
        ]
        name_parts = [part for part in parts if part and part.lower() not in NA_VALUES]
        full_name = " ".join(name_parts) if name_parts else "UNKNOWN"
        relationships = [
            item.text.strip()
            for item in related.findall("relatedPersonRelationshipList/relationship")
            if item.text and item.text.strip()
        ]
        clarification = _text(related, "relationshipClarification")
        persons.append(
            {
                "full_name": full_name,
                "relationships": ", ".join(relationships) if relationships else None,
                "is_entity_not_person": int(_looks_like_entity(full_name, clarification)),
            }
        )

    is_40_act = (_text(offering, "industryGroup/investmentFundInfo/is40Act") or "").lower()
    return {
        "accession_number": accession_number,
        "cik": (_text(issuer, "cik") or "").zfill(10),
        "issuer_name": _text(issuer, "entityName") or "UNKNOWN",
        "state_of_inc": _text(issuer, "jurisdictionOfInc"),
        "entity_type": _text(issuer, "entityType") or _text(issuer, "entityTypeOtherDesc"),
        "year_of_inc": _text(issuer, "yearOfInc/value"),
        "city": _text(address, "city"),
        "state_or_country": _text(address, "stateOrCountry"),
        "form_type": form_type,
        "filing_date": filing_date,
        "industry_group": _text(offering, "industryGroup/industryGroupType"),
        "federal_exemptions": ", ".join(exemptions),
        "is_40_act": 1 if is_40_act in {"true", "1", "y"} else 0,
        "total_offering_amount": _float_or_none(_text(offering, "offeringSalesAmounts/totalOfferingAmount")),
        "total_amount_sold": _float_or_none(_text(offering, "offeringSalesAmounts/totalAmountSold")),
        "date_of_first_sale": _text(offering, "typeOfFiling/dateOfFirstSale/value"),
        "persons": persons,
    }


def _month_windows(start_date: date, end_date: date, buckets: int = 18) -> list[tuple[str, str]]:
    total_days = max((end_date - start_date).days, 1)
    step = max(total_days // buckets, 1)
    windows: list[tuple[str, str]] = []
    current = start_date
    for index in range(buckets):
        end = end_date if index == buckets - 1 else min(current + timedelta(days=step - 1), end_date)
        windows.append((current.isoformat(), end.isoformat()))
        current = end + timedelta(days=1)
        if current > end_date:
            break
    return windows


def _upsert_form_d(
    conn: sqlite3.Connection,
    parsed: dict[str, Any],
    *,
    source_url: str,
    retrieved_at: str,
) -> None:
    cik = parsed["cik"]
    accession = parsed["accession_number"]
    persons = parsed["persons"]
    has_named_individual = int(
        any(person["is_entity_not_person"] == 0 and person["full_name"] != "UNKNOWN" for person in persons)
    )

    conn.execute(
        """
        INSERT INTO issuers (
            cik, issuer_name, state_of_inc, entity_type, year_of_inc, city,
            state_or_country, source_url, retrieved_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(cik) DO UPDATE SET
            issuer_name = excluded.issuer_name,
            state_of_inc = COALESCE(excluded.state_of_inc, issuers.state_of_inc),
            entity_type = COALESCE(excluded.entity_type, issuers.entity_type),
            year_of_inc = COALESCE(excluded.year_of_inc, issuers.year_of_inc),
            city = COALESCE(excluded.city, issuers.city),
            state_or_country = COALESCE(excluded.state_or_country, issuers.state_or_country),
            source_url = excluded.source_url,
            retrieved_at = excluded.retrieved_at
        """,
        (
            cik, parsed["issuer_name"], parsed["state_of_inc"], parsed["entity_type"],
            parsed["year_of_inc"], parsed["city"], parsed["state_or_country"],
            source_url, retrieved_at,
        ),
    )
    conn.execute(
        """
        INSERT INTO filings (
            accession_number, cik, form_type, filing_date, industry_group, federal_exemptions,
            is_40_act, total_offering_amount, total_amount_sold, date_of_first_sale,
            has_named_individual, source_url, retrieved_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(accession_number) DO UPDATE SET
            industry_group = excluded.industry_group,
            federal_exemptions = excluded.federal_exemptions,
            is_40_act = excluded.is_40_act,
            total_offering_amount = excluded.total_offering_amount,
            total_amount_sold = excluded.total_amount_sold,
            date_of_first_sale = excluded.date_of_first_sale,
            has_named_individual = excluded.has_named_individual,
            source_url = excluded.source_url,
            retrieved_at = excluded.retrieved_at
        """,
        (
            accession, cik, parsed["form_type"], parsed["filing_date"],
            parsed["industry_group"], parsed["federal_exemptions"], parsed["is_40_act"],
            parsed["total_offering_amount"], parsed["total_amount_sold"],
            parsed["date_of_first_sale"], has_named_individual, source_url, retrieved_at,
        ),
    )
    conn.execute("DELETE FROM related_persons WHERE accession_number = ?", (accession,))
    for person in persons:
        conn.execute(
            """
            INSERT INTO related_persons (
                accession_number, cik, full_name, relationships,
                is_entity_not_person, source_url, retrieved_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                accession, cik, person["full_name"], person["relationships"],
                person["is_entity_not_person"], source_url, retrieved_at,
            ),
        )


def collect_form_d_sample(conn: sqlite3.Connection, client: HttpClient) -> dict[str, Any]:
    """Collect a reproducible sample from the SEC EFTS index"""
    rng = random.Random(RANDOM_SEED)
    end = date.today()
    start = end - timedelta(days=LOOKBACK_DAYS)
    windows = _month_windows(start, end)
    per_bucket = max(math.ceil(SAMPLE_SIZE / len(windows)), 1)
    universe_total = 0
    hits_to_fetch: list[dict[str, Any]] = []

    for window_start, window_end in windows:
        params = urlencode(
            {
                "forms": "D,D/A",
                "dateRange": "custom",
                "startdt": window_start,
                "enddt": window_end,
                "size": "100",
            }
        )
        result = client.get(
            f"{EFTS_SEARCH_URL}?{params}",
            source_name="sec_efts_index",
            entity_key=f"{window_start}_{window_end}",
        )
        if not result.ok or not result.text:
            logger.warning("Failed EFTS bucket %s..%s: %s", window_start, window_end, result.error)
            continue
        try:
            payload = json.loads(result.text)
        except json.JSONDecodeError:
            continue
        universe_total += int(payload.get("hits", {}).get("total", {}).get("value", 0))
        hits = payload.get("hits", {}).get("hits", [])
        if hits:
            hits_to_fetch.extend(rng.sample(hits, k=min(per_bucket, len(hits))))

    hits_to_fetch = hits_to_fetch[:SAMPLE_SIZE]
    ingested = 0
    failed = 0
    for hit in hits_to_fetch:
        source = hit.get("_source", {})
        ciks = source.get("ciks") or []
        accession = source.get("adsh")
        if not ciks or not accession:
            continue
        hit_id = hit.get("_id", "")
        filename = hit_id.split(":", 1)[1] if ":" in hit_id else "primary_doc.xml"
        xml_url = (
            f"https://www.sec.gov/Archives/edgar/data/{int(ciks[0])}/"
            f"{accession.replace('-', '')}/{filename}"
        )
        xml_result = client.get(xml_url, source_name="sec_form_d_xml", entity_key=accession)
        if not xml_result.ok or not xml_result.text:
            failed += 1
            continue
        try:
            parsed = parse_form_d_xml(
                xml_result.text,
                accession_number=accession,
                filing_date=source.get("file_date") or "",
                form_type=source.get("form") or "D",
            )
            _upsert_form_d(conn, parsed, source_url=xml_url, retrieved_at=xml_result.retrieved_at)
            ingested += 1
        except ET.ParseError:
            failed += 1

    conn.commit()
    metadata = {
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "universe_total_filings": universe_total,
        "target_sample_size": SAMPLE_SIZE,
        "ingested_filings": ingested,
        "failed_filings": failed,
        "selection_method": (
            f"Time-stratified across {len(windows)} monthly buckets "
            f"(seed={RANDOM_SEED}, <=100 hits/bucket via SEC EFTS)."
        ),
    }
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    (DATA_DIR / "sampling_summary.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    logger.info("Ingested %d/%d Form D filings (18-month EFTS universe ~%d)", ingested, len(hits_to_fetch), universe_total)
    return metadata


def _replace_signals(
    conn: sqlite3.Connection,
    cik: str,
    source_name: str,
    signals: list[tuple[str, str]],
    *,
    source_url: str,
    retrieved_at: str,
) -> None:
    conn.execute(
        "DELETE FROM external_signals WHERE cik = ? AND source_name = ?",
        (cik, source_name),
    )
    for signal_type, signal_value in signals:
        conn.execute(
            """
            INSERT INTO external_signals (
                cik, source_name, signal_type, signal_value, source_url, retrieved_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (cik, source_name, signal_type, signal_value, source_url, retrieved_at),
        )


def collect_sec_submissions(conn: sqlite3.Connection, client: HttpClient) -> int:
    """Collect SEC company metadata and pointers to related public filings"""
    issuers = query_all(conn, "SELECT cik FROM issuers ORDER BY cik")
    collected = 0
    for issuer in issuers:
        cik = issuer["cik"]
        url = SUBMISSIONS_URL.format(cik=cik)
        result = client.get(url, source_name="sec_submissions", entity_key=cik)
        if not result.ok or not result.text:
            logger.warning("SEC submissions unavailable for %s: %s", cik, result.error)
            continue
        try:
            data = json.loads(result.text)
        except json.JSONDecodeError:
            logger.warning("Invalid SEC submissions JSON for %s", cik)
            continue

        recent_filings = data.get("filings", {}).get("recent", {})
        recent_forms = recent_filings.get("form", [])
        useful_forms = sorted(set(recent_forms) & {"3", "4", "5", "SC 13D", "SC 13G", "D", "D/A"})
        related_urls = []
        accessions = recent_filings.get("accessionNumber", [])
        documents = recent_filings.get("primaryDocument", [])
        for form, accession, document in zip(recent_forms, accessions, documents):
            if form in {"3", "4", "5", "SC 13D", "SC 13G"} and accession and document:
                related_urls.append(
                    f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/"
                    f"{accession.replace('-', '')}/{document}"
                )
        signals = [
            ("sic", str(data.get("sic") or "")),
            ("sic_description", str(data.get("sicDescription") or "")),
            ("related_public_forms", ",".join(useful_forms)),
            ("related_filing_urls", "|".join(related_urls[:5])),
            (
                "has_securitization_filings",
                str(bool(set(recent_forms) & {"ABS-EE", "10-D", "SF-1", "SF-3"})).lower(),
            ),
        ]
        website = (data.get("website") or data.get("investorWebsite") or "").strip()
        if website:
            conn.execute("UPDATE issuers SET website_domain = ? WHERE cik = ?", (website, cik))
            signals.append(("sec_website", website))
        _replace_signals(
            conn,
            cik,
            "sec_submissions",
            signals,
            source_url=url,
            retrieved_at=result.retrieved_at,
        )
        collected += 1
    conn.commit()
    logger.info("SEC submissions: enriched %d/%d issuers", collected, len(issuers))
    return collected


def _company_tokens(name: str) -> list[str]:
    cleaned = re.sub(
        r"\b(incorporated|corporation|company|limited|inc|corp|llc|ltd|lp|plc)\b\.?",
        " ",
        name,
        flags=re.IGNORECASE,
    )
    ignored = {"the", "and", "of", "for", "fund", "holdings", "partners"}
    return [
        token
        for token in re.findall(r"[a-z0-9]{2,}", cleaned.lower())
        if token not in ignored
    ][:2]


def _clean_company_name(name: str) -> str:
    cleaned = name.strip()
    suffix = r",?\s*\b(inc\.?|incorporated|corp\.?|corporation|llc|l\.l\.c\.?|lp|l\.p\.?|ltd\.?|limited|plc|co\.?)\s*$"
    for _ in range(2):
        cleaned = re.sub(suffix, "", cleaned, flags=re.IGNORECASE).strip(" ,.")
    return cleaned or name.strip()


def _normalized_company_name(name: str) -> str:
    return "".join(re.findall(r"[a-z0-9]+", _clean_company_name(name).lower()))


def collect_ny_registry(conn: sqlite3.Connection, client: HttpClient) -> int:
    """Cross check New York issuers against the public NY Department of State registry"""
    issuers = query_all(
        conn,
        """
        SELECT cik, issuer_name
        FROM issuers i
        WHERE UPPER(COALESCE(state_of_inc, '')) = 'NEW YORK'
           OR UPPER(COALESCE(state_or_country, '')) = 'NY'
        ORDER BY cik
        """,
    )
    matched = 0
    for issuer in issuers:
        cik = issuer["cik"]
        name = _clean_company_name(issuer["issuer_name"]).upper().replace("'", "''")
        query = urlencode({"$where": f"upper(current_entity_name) like '{name}%'", "$limit": 3})
        url = f"{NY_REGISTRY_URL}?{query}"
        result = client.get(url, source_name="ny_dos_registry", entity_key=cik, timeout=10, retries=1)
        if not result.ok or not result.text:
            logger.warning("New York registry unavailable for %s: %s", cik, result.error)
            continue
        try:
            records = json.loads(result.text)
        except json.JSONDecodeError:
            logger.warning("Invalid New York registry JSON for %s", cik)
            continue
        normalized_name = _normalized_company_name(issuer["issuer_name"])
        record = next(
            (
                item
                for item in records
                if _normalized_company_name(item.get("current_entity_name") or "") == normalized_name
            ),
            None,
        )
        if not record:
            _replace_signals(
                conn,
                cik,
                "ny_dos_registry",
                [],
                source_url=url,
                retrieved_at=result.retrieved_at,
            )
            continue
        signals = [
            ("ny_dos_id", str(record.get("dos_id") or "")),
            ("ny_entity_type", str(record.get("entity_type") or "")),
            ("ny_dos_process_name", str(record.get("dos_process_name") or "")),
            ("ny_initial_filing_date", str(record.get("initial_dos_filing_date") or "")),
        ]
        _replace_signals(
            conn,
            cik,
            "ny_dos_registry",
            signals,
            source_url=url,
            retrieved_at=result.retrieved_at,
        )
        matched += 1
    conn.commit()
    logger.info("New York registry: matched %d/%d issuers", matched, len(issuers))
    return matched


class _PageText(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.title = False
        self.title_text: list[str] = []
        self.text: list[str] = []
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "title":
            self.title = True
        if tag.lower() == "a":
            href = dict(attrs).get("href")
            if href:
                self.links.append(href.lower())

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "title":
            self.title = False

    def handle_data(self, data: str) -> None:
        self.text.append(data)
        if self.title:
            self.title_text.append(data)


def collect_company_websites(conn: sqlite3.Connection, client: HttpClient) -> int:
    """Probe verified issuer websites for basic operational signals."""
    issuers = query_all(
        conn,
        """
        SELECT DISTINCT i.cik, i.issuer_name, i.website_domain
        FROM issuers i
        WHERE i.website_domain IS NOT NULL AND i.website_domain != ''
        ORDER BY i.cik
        """,
    )
    verified = 0
    for issuer in issuers:
        cik = issuer["cik"]
        website = issuer["website_domain"].strip()
        url = website if website.startswith(("http://", "https://")) else f"https://{website}"
        result = client.get(
            url,
            source_name="company_website",
            entity_key=cik,
            timeout=8,
            retries=1,
        )
        if not result.ok or not result.text:
            logger.warning("Company website unavailable for %s: %s", cik, result.error)
            continue
        parser = _PageText()
        parser.feed(result.text[:200_000])
        title = " ".join(parser.title_text).strip()[:160]
        tokens = _company_tokens(issuer["issuer_name"])
        if tokens and not any(token in title.lower() for token in tokens):
            logger.info("Skipping unverified website match for %s (%s)", cik, url)
            _replace_signals(
                conn,
                cik,
                "company_website",
                [],
                source_url=url,
                retrieved_at=result.retrieved_at,
            )
            continue
        text = " ".join(parser.text).lower()
        links = " ".join(parser.links)
        content = f"{text} {links}"
        signals = [
            ("site_title", title),
            ("has_careers", str(any(term in content for term in ("careers", "jobs", "open roles", "we're hiring"))).lower()),
            ("has_product", str(any(term in content for term in ("product", "platform", "pricing", "solutions"))).lower()),
            ("has_support", str(any(term in content for term in ("support", "help center", "documentation"))).lower()),
        ]
        _replace_signals(
            conn,
            cik,
            "company_website",
            signals,
            source_url=url,
            retrieved_at=result.retrieved_at,
        )
        verified += 1
    conn.commit()
    logger.info("Company websites: verified %d/%d issuer sites", verified, len(issuers))
    return verified
