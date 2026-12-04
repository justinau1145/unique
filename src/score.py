from __future__ import annotations

import csv
import json
import sqlite3
from pathlib import Path
from typing import Any

from src.db import DATA_DIR, query_all

SCORED_COLUMNS = [
    "cik",
    "issuer_name",
    "person_name",
    "role",
    "identity_source_url",
    "identity_retrieved_at",
    "role_source_url",
    "role_retrieved_at",
    "wealth_band",
    "wealth_assumptions",
    "wealth_source_url",
    "wealth_retrieved_at",
    "liquidity_timing",
    "liquidity_source_url",
    "liquidity_retrieved_at",
    "intro_strength",
    "intro_rationale",
    "intro_source_url",
    "intro_retrieved_at",
]


def write_coverage_report(conn: sqlite3.Connection, out_path: Path) -> dict[str, Any]:
    """Run SQL queries and write the part 1 summary report"""
    summary = query_all(
        conn,
        """
        SELECT
            COUNT(*) AS total_filings,
            COUNT(DISTINCT cik) AS distinct_issuers,
            COALESCE(SUM(has_named_individual), 0) AS filings_with_named_individual,
            COALESCE(ROUND(100.0 * AVG(has_named_individual), 2), 0.0) AS pct_with_named_individual
        FROM filings
        """,
    )[0]
    operating = query_all(
        conn,
        """
        SELECT
            COUNT(DISTINCT f.cik) AS operating_issuers,
            COUNT(*) AS operating_filings,
            COALESCE(
                ROUND(
                    100.0 * COUNT(DISTINCT f.cik) /
                    NULLIF((SELECT COUNT(DISTINCT cik) FROM filings), 0),
                    2
                ),
                0.0
            ) AS pct_operating_issuers,
            COALESCE(
                ROUND(
                    100.0 * COUNT(*) /
                    NULLIF((SELECT COUNT(*) FROM filings), 0),
                    2
                ),
                0.0
            ) AS pct_operating_filings
        FROM filings f
        JOIN issuers i ON i.cik = f.cik
        WHERE UPPER(COALESCE(i.entity_type, '')) = 'CORPORATION'
          AND COALESCE(f.is_40_act, 0) = 0
          AND UPPER(COALESCE(f.industry_group, '')) NOT LIKE '%POOLED INVESTMENT%'
          AND LOWER(COALESCE(i.issuer_name, '')) NOT LIKE '% fund%'
          AND LOWER(COALESCE(i.issuer_name, '')) NOT LIKE '% capital%'
          AND LOWER(COALESCE(i.issuer_name, '')) NOT LIKE '% partners%'
          AND LOWER(COALESCE(i.issuer_name, '')) NOT LIKE '% holdings%'
          AND LOWER(COALESCE(i.issuer_name, '')) NOT LIKE '% spv%'
          AND LOWER(COALESCE(i.issuer_name, '')) NOT LIKE '% trust%'
        """,
    )[0]
    summary.update(operating)
    by_state = query_all(
        conn,
        """
        SELECT
            COALESCE(i.state_of_inc, 'UNKNOWN') AS state_of_inc,
            COUNT(*) AS filings,
            ROUND(100.0 * COUNT(*) / NULLIF((SELECT COUNT(*) FROM filings), 0), 2) AS pct
        FROM filings f JOIN issuers i ON f.cik = i.cik
        GROUP BY COALESCE(i.state_of_inc, 'UNKNOWN')
        ORDER BY filings DESC LIMIT 15
        """,
    )
    by_entity = query_all(
        conn,
        """
        SELECT
            COALESCE(i.entity_type, 'UNKNOWN') AS entity_type,
            COUNT(*) AS filings,
            ROUND(100.0 * COUNT(*) / NULLIF((SELECT COUNT(*) FROM filings), 0), 2) AS pct
        FROM filings f JOIN issuers i ON f.cik = i.cik
        GROUP BY COALESCE(i.entity_type, 'UNKNOWN')
        ORDER BY filings DESC
        """,
    )
    sampling_meta: dict[str, Any] = {}
    sampling_file = DATA_DIR / "sampling_summary.json"
    if sampling_file.exists():
        sampling_meta = json.loads(sampling_file.read_text(encoding="utf-8"))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Part 1: Form D Coverage Gap Report",
        "",
        "## Sample Summary",
        f"- **18-month Form D universe (SEC EFTS total):** {sampling_meta.get('universe_total_filings', 'N/A')}",
        f"- **Window:** {sampling_meta.get('window_start', 'N/A')} to {sampling_meta.get('window_end', 'N/A')}",
        f"- **Selection method:** {sampling_meta.get('selection_method', 'N/A')}",
        f"- **Filings ingested in sample:** {summary['total_filings']}",
        f"- **Distinct issuers in sample:** {summary['distinct_issuers']}",
        f"- **Filings with >=1 named human individual:** {summary['filings_with_named_individual']} ({summary['pct_with_named_individual']}%)",
        f"- **Distinct issuers with an operating-company-looking Form D profile:** {summary['operating_issuers']} ({summary['pct_operating_issuers']}%)",
        f"- **Filings associated with operating-company-looking profiles:** {summary['operating_filings']} ({summary['pct_operating_filings']}%)",
        "",
        "## Top States of Registration",
        "| State of Inc | Filings | % of Sample |",
        "| --- | ---: | ---: |",
        *[f"| {r['state_of_inc']} | {r['filings']} | {r['pct']}% |" for r in by_state],
        "",
        "## Entity Type Breakdown",
        "| Entity Type | Filings | % of Sample |",
        "| --- | ---: | ---: |",
        *[f"| {r['entity_type']} | {r['filings']} | {r['pct']}% |" for r in by_entity],
        "",
    ]
    out_path.write_text("\n".join(lines), encoding="utf-8")
    return summary


def export_scored_30(conn: sqlite3.Connection, out_csv: Path, limit: int = 30) -> int:
    """Export distinct named people for part 4"""
    rows = query_all(
        conn,
        """
        WITH candidates AS (
            SELECT
                i.cik,
                i.issuer_name,
                rp.full_name AS person_name,
                COALESCE(rp.relationships, 'Executive/Director') AS role,
                rp.source_url AS role_source_url,
                rp.retrieved_at AS role_retrieved_at,
                f.source_url AS identity_source_url,
                f.retrieved_at AS identity_retrieved_at,
                f.total_amount_sold,
                f.total_offering_amount,
                ROW_NUMBER() OVER (
                    PARTITION BY LOWER(TRIM(rp.full_name))
                    ORDER BY
                        COALESCE(f.total_amount_sold, f.total_offering_amount, 0) DESC,
                        f.filing_date DESC,
                        f.accession_number DESC
                ) AS person_filing_rank
            FROM related_persons rp
            JOIN filings f ON f.accession_number = rp.accession_number
            JOIN issuers i ON i.cik = rp.cik
            JOIN issuer_classifications c ON c.cik = i.cik
            WHERE c.predicted_category = 'operating_company'
              AND rp.is_entity_not_person = 0
              AND rp.full_name != 'UNKNOWN'
        )
        SELECT *
        FROM candidates
        WHERE person_filing_rank = 1
        ORDER BY
            COALESCE(total_amount_sold, total_offering_amount, 0) DESC,
            issuer_name,
            person_name
        LIMIT ?
        """,
        (limit,),
    )
    if len(rows) < limit:
        raise ValueError(
            f"Part 4 needs {limit} distinct people from classified operating companies; found {len(rows)}"
        )

    out_csv.parent.mkdir(parents=True, exist_ok=True)
    with out_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SCORED_COLUMNS)
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {
                    "cik": row["cik"],
                    "issuer_name": row["issuer_name"],
                    "person_name": row["person_name"],
                    "role": row["role"],
                    "identity_source_url": row["identity_source_url"],
                    "identity_retrieved_at": row["identity_retrieved_at"],
                    "role_source_url": row["role_source_url"],
                    "role_retrieved_at": row["role_retrieved_at"],
                    "wealth_band": "Unknown — not estimable from collected public evidence",
                    "wealth_assumptions": (
                        "Form D identifies a related person and issuer fundraising, but does not disclose "
                        "this person's ownership percentage, personal holdings, or net worth. Offering size "
                        "is not treated as personal wealth."
                    ),
                    "wealth_source_url": row["identity_source_url"],
                    "wealth_retrieved_at": row["identity_retrieved_at"],
                    "liquidity_timing": "Cannot determine from collected public evidence",
                    "liquidity_source_url": row["identity_source_url"],
                    "liquidity_retrieved_at": row["identity_retrieved_at"],
                    "intro_strength": "Weak / unverified",
                    "intro_rationale": (
                        "The Form D confirms this person's issuer role only; no shared board, fund, or "
                        "other introduction edge was verified in the collected sources."
                    ),
                    "intro_source_url": row["identity_source_url"],
                    "intro_retrieved_at": row["identity_retrieved_at"],
                }
            )
    return len(rows)
