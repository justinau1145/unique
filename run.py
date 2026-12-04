"""Single-command entrypoint for Parts 1-4 of the Form D case study."""

from __future__ import annotations

import logging

from src.classify import classify_all, evaluate_manual_labels, write_classification_report
from src.collect import (
    collect_company_websites,
    collect_form_d_sample,
    collect_ny_registry,
    collect_sec_submissions,
)
from src.db import DATA_DIR, HttpClient, connect_db
from src.score import export_scored_30, write_coverage_report

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
logger = logging.getLogger(__name__)


def main() -> None:
    conn = connect_db()
    try:
        client = HttpClient(conn)
        collect_form_d_sample(conn, client)
        collect_sec_submissions(conn, client)
        collect_ny_registry(conn, client)
        collect_company_websites(conn, client)
        n_classified = classify_all(conn)
        logger.info("Classified %d issuers", n_classified)

        summary = write_coverage_report(conn, DATA_DIR / "coverage_report.md")
        logger.info("Coverage summary: %s", summary)

        metrics = evaluate_manual_labels(conn, DATA_DIR / "labeled_50.csv")
        if metrics is None:
            logger.warning("Manual label evaluation unavailable; check data/labeled_50.csv")
        else:
            write_classification_report(metrics, DATA_DIR / "classification_report.md")
            logger.info("Manual-label evaluation: %s", metrics)

        n_scored = export_scored_30(conn, DATA_DIR / "scored_30.csv", limit=30)
        logger.info("Exported %d Part 4 people", n_scored)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
