PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS raw_documents (
    source_name   TEXT NOT NULL,
    entity_key    TEXT NOT NULL,
    source_url    TEXT NOT NULL,
    retrieved_at  TEXT NOT NULL,
    http_status   INTEGER,
    raw_payload   TEXT,
    error_message TEXT,
    PRIMARY KEY (source_name, entity_key, source_url)
);

CREATE TABLE IF NOT EXISTS issuers (
    cik              TEXT PRIMARY KEY,
    issuer_name      TEXT NOT NULL,
    state_of_inc     TEXT,
    entity_type      TEXT,
    year_of_inc      TEXT,
    city             TEXT,
    state_or_country TEXT,
    website_domain   TEXT,
    source_url       TEXT NOT NULL,
    retrieved_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS filings (
    accession_number      TEXT PRIMARY KEY,
    cik                   TEXT NOT NULL REFERENCES issuers(cik),
    form_type             TEXT NOT NULL,
    filing_date           TEXT NOT NULL,
    industry_group        TEXT,
    federal_exemptions    TEXT,
    is_40_act             INTEGER,
    total_offering_amount REAL,
    total_amount_sold     REAL,
    date_of_first_sale    TEXT,
    has_named_individual  INTEGER NOT NULL DEFAULT 0,
    source_url            TEXT NOT NULL,
    retrieved_at          TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS related_persons (
    person_id            INTEGER PRIMARY KEY AUTOINCREMENT,
    accession_number     TEXT NOT NULL REFERENCES filings(accession_number),
    cik                  TEXT NOT NULL REFERENCES issuers(cik),
    full_name            TEXT NOT NULL,
    relationships        TEXT,
    is_entity_not_person INTEGER NOT NULL DEFAULT 0,
    source_url           TEXT NOT NULL,
    retrieved_at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS external_signals (
    signal_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    cik          TEXT NOT NULL REFERENCES issuers(cik),
    source_name  TEXT NOT NULL,
    signal_type  TEXT NOT NULL,
    signal_value TEXT,
    source_url   TEXT NOT NULL,
    retrieved_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS issuer_classifications (
    cik                TEXT PRIMARY KEY REFERENCES issuers(cik),
    predicted_category TEXT NOT NULL,
    rule_trace         TEXT,
    classified_at      TEXT NOT NULL
);
