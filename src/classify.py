"""Part 3: 4-category issuer classifier and 50-record precision/recall evaluation."""

from __future__ import annotations

import csv
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.db import query_all

CATEGORIES = (
    "operating_company",
    "fund_or_management_company",
    "spv_or_syndicate_vehicle",
    "shell_or_holding_entity",
)

SPV_RE = re.compile(
    r"\b(spv|co-?invest\w*|syndicate|series\s+[a-z0-9]+|feeder|investors?|dst|statutory\s+trust|real\s+estate\s+exchange|securitiz\w*|receivables|note\s+issuer)\b",
    re.IGNORECASE,
)
FUND_RE = re.compile(
    r"\b(fund|capital|ventures|partners|management|advisors|advisers|reit|private\s+credit|equity\s+l\.?p\.?|lp|l\.p\.)\b",
    re.IGNORECASE,
)
HOLDING_RE = re.compile(
    r"\b(holdings?|holdco|parent|acquisition|merger|spac|shell|blank\s+check|trust)\b",
    re.IGNORECASE,
)
FUND_SICS = {"6722", "6726", "6282", "6798"}
HOLDING_SICS = {"6719", "6770"}
SPV_SICS = {"6189"}


def classify_issuer(row: dict[str, Any]) -> tuple[str, str]:
    """Return a rule-based category and trace from Form D and collected public signals"""
    name = row.get("issuer_name") or ""
    industry = (row.get("industry_group") or "").lower()
    exemptions = (row.get("federal_exemptions") or "").lower()
    entity_type = (row.get("entity_type") or "").lower()
    is_40_act = bool(row.get("is_40_act"))
    sic = str(row.get("sic") or "").strip()
    has_web = bool(row.get("has_operational_web"))
    has_abs = bool(row.get("has_securitization_filings"))

    # 1. SPVs, DST syndicates, and structured finance vehicles
    if has_abs or sic in SPV_SICS:
        return "spv_or_syndicate_vehicle", "sec_securitization_or_abs_sic"
    if SPV_RE.search(name):
        return "spv_or_syndicate_vehicle", "name_matches_spv_dst_or_syndicate"
    if entity_type == "business trust" and not has_web:
        return "spv_or_syndicate_vehicle", "business_trust_without_operational_web"

    # Explicit holding-company names take priority over broad fund-industry codes.
    if HOLDING_RE.search(name) and not has_web:
        return "shell_or_holding_entity", "holding_name_without_operational_web"

    # 2. Funds and investment management companies
    if "pooled investment" in industry or "investment fund" in industry or "3c" in exemptions or is_40_act:
        return "fund_or_management_company", "form_d_investment_fund_or_3c_exemption"
    if sic in FUND_SICS:
        return "fund_or_management_company", "sec_investment_sic"
    # 3. Shell and holding entities
    if sic in HOLDING_SICS and not has_web:
        return "shell_or_holding_entity", "sec_holding_or_spac_sic"
    # 4. Name-based fund fallback when no operating website exists
    if FUND_RE.search(name) and not has_web:
        return "fund_or_management_company", "fund_name_without_operational_web"

    # 5. Operating company (verified by website, public non-fund filings, or non-vehicle Form D)
    if has_web:
        return "operating_company", "verified_operational_website"
    return "operating_company", "default_non_vehicle_issuer"


def classify_all(conn: sqlite3.Connection) -> int:
    rows = query_all(
        conn,
        """
        SELECT
            i.cik,
            i.issuer_name,
            i.entity_type,
            MAX(f.industry_group) AS industry_group,
            GROUP_CONCAT(DISTINCT f.federal_exemptions) AS federal_exemptions,
            MAX(COALESCE(f.is_40_act, 0)) AS is_40_act,
            MAX(CASE WHEN e.signal_type = 'sic' THEN e.signal_value END) AS sic,
            MAX(CASE WHEN e.signal_type = 'has_securitization_filings' AND e.signal_value = 'true' THEN 1 ELSE 0 END) AS has_securitization_filings,
            MAX(CASE WHEN e.signal_type IN ('has_careers', 'has_product', 'has_support')
                     AND e.signal_value = 'true' THEN 1 ELSE 0 END) AS has_operational_web
        FROM issuers i
        LEFT JOIN filings f ON i.cik = f.cik
        LEFT JOIN external_signals e ON i.cik = e.cik
        GROUP BY i.cik, i.issuer_name, i.entity_type
        """,
    )
    now = datetime.now(timezone.utc).isoformat()
    for row in rows:
        category, trace = classify_issuer(row)
        conn.execute(
            """
            INSERT INTO issuer_classifications (cik, predicted_category, rule_trace, classified_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(cik) DO UPDATE SET
                predicted_category = excluded.predicted_category,
                rule_trace = excluded.rule_trace,
                classified_at = excluded.classified_at
            """,
            (row["cik"], category, trace, now),
        )
    conn.commit()
    return len(rows)


def evaluate_manual_labels(conn: sqlite3.Connection, labels_csv: Path) -> dict[str, dict[str, float]] | None:
    """Compute precision, recall, F1, and support against data/labeled_50.csv"""
    if not labels_csv.exists():
        return None
    pairs: list[tuple[str, str]] = []
    with labels_csv.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            cik = (row.get("cik") or "").strip()
            true_cat = (row.get("true_category") or "").strip()
            if not cik or not true_cat:
                continue
            pred = conn.execute(
                "SELECT predicted_category FROM issuer_classifications WHERE cik = ?",
                (cik.zfill(10),),
            ).fetchone()
            if pred:
                pairs.append((true_cat, pred["predicted_category"]))

    if not pairs:
        return None

    metrics: dict[str, dict[str, float]] = {}
    for cat in CATEGORIES:
        tp = sum(1 for t, p in pairs if t == cat and p == cat)
        fp = sum(1 for t, p in pairs if t != cat and p == cat)
        fn = sum(1 for t, p in pairs if t == cat and p != cat)
        precision = tp / (tp + fp) if (tp + fp) else 0.0
        recall = tp / (tp + fn) if (tp + fn) else 0.0
        f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
        metrics[cat] = {
            "precision": round(precision, 3),
            "recall": round(recall, 3),
            "f1": round(f1, 3),
            "support": float(tp + fn),
        }
    overall_acc = sum(1 for t, p in pairs if t == p) / len(pairs)
    metrics["overall"] = {"accuracy": round(overall_acc, 3), "total": float(len(pairs))}
    return metrics


def write_classification_report(metrics: dict[str, dict[str, float]], out_path: Path) -> None:
    """Write the measured manual-label precision and recall."""
    lines = [
        "# Part 3: Manual-label evaluation",
        "",
        "Precision and recall are measured against the 50 manually reviewed Form D labels in `labeled_50.csv`.",
        "The labels were selected with random seed 42 and use many of the same visible Form D fields as "
        "the rules, so this is a check rather than an separate holdout set evaluation.",
        "",
        "| Category | Precision | Recall | F1 | Support |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for category in CATEGORIES:
        row = metrics[category]
        lines.append(
            f"| {category} | {row['precision']:.3f} | {row['recall']:.3f} | "
            f"{row['f1']:.3f} | {int(row['support'])} |"
        )
    overall = metrics["overall"]
    lines.extend(
        [
            "",
            f"Overall accuracy: {overall['accuracy']:.3f} across {int(overall['total'])} labeled issuers.",
            "Note: The shell/holding estimate is based on one labeled issuer.",
            "",
            "Error pattern: an issuer's Form D legal name and investment fund exemption can make an operating "
            "business or a single-deal vehicle look like a fund. Therefore public evidence collected here does  "
            "not reveal private company operations or ownership structure.",
            "",
        ]
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines), encoding="utf-8")
