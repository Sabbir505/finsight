-- FinSight database schema (SQLite)
-- Every figure and claim keeps a path back to its source document.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS companies (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    ticker      TEXT NOT NULL UNIQUE,
    exchange    TEXT,
    industry    TEXT,
    description TEXT,
    cik         TEXT,
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS documents (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id       INTEGER NOT NULL REFERENCES companies(id),
    title            TEXT NOT NULL,
    document_type    TEXT NOT NULL,              -- 10-K, 10-Q, 8-K, earnings, upload
    fiscal_year      INTEGER,
    fiscal_period    TEXT,                      -- FY, Q1..Q4
    publication_date TEXT,
    source_url       TEXT,
    local_path       TEXT,
    page_count       INTEGER,
    content_hash     TEXT UNIQUE,
    accession_number TEXT,
    amendment        INTEGER NOT NULL DEFAULT 0,
    is_duplicate_of  INTEGER REFERENCES documents(id),
    extraction_status TEXT NOT NULL DEFAULT 'pending', -- pending|parsed|extracted|failed
    extraction_error TEXT,
    created_at       TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS ix_documents_company ON documents(company_id, fiscal_year, document_type);

CREATE TABLE IF NOT EXISTS document_pages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id     INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page_number     INTEGER NOT NULL,
    extracted_text  TEXT NOT NULL,
    section_heading TEXT,
    UNIQUE(document_id, page_number)
);

CREATE VIRTUAL TABLE IF NOT EXISTS document_pages_fts USING fts5(
    extracted_text,
    content='document_pages',
    content_rowid='id'
);

CREATE TRIGGER IF NOT EXISTS document_pages_ai AFTER INSERT ON document_pages BEGIN
    INSERT INTO document_pages_fts(rowid, extracted_text) VALUES (new.id, new.extracted_text);
END;
CREATE TRIGGER IF NOT EXISTS document_pages_ad AFTER DELETE ON document_pages BEGIN
    INSERT INTO document_pages_fts(document_pages_fts, rowid, extracted_text)
    VALUES ('delete', old.id, old.extracted_text);
END;
CREATE TRIGGER IF NOT EXISTS document_pages_au AFTER UPDATE ON document_pages BEGIN
    INSERT INTO document_pages_fts(document_pages_fts, rowid, extracted_text)
    VALUES ('delete', old.id, old.extracted_text);
    INSERT INTO document_pages_fts(rowid, extracted_text) VALUES (new.id, new.extracted_text);
END;

CREATE TABLE IF NOT EXISTS financial_metrics (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id          INTEGER NOT NULL REFERENCES companies(id),
    document_id         INTEGER REFERENCES documents(id),
    metric_name         TEXT NOT NULL,   -- revenue, gross_profit, operating_income ...
    metric_category     TEXT,            -- income_statement|balance_sheet|cash_flow|segment
    value               REAL NOT NULL,
    currency            TEXT NOT NULL DEFAULT 'USD',
    unit                TEXT NOT NULL DEFAULT 'USD',
    fiscal_year         INTEGER NOT NULL,
    fiscal_period       TEXT NOT NULL,   -- FY|Q1|Q2|Q3|Q4
    period_start        TEXT,
    period_end          TEXT,
    reporting_basis     TEXT NOT NULL,   -- reported|normalized|calculated
    source_page         INTEGER,
    source_section      TEXT,
    source_xbrl_tag     TEXT,
    extraction_confidence REAL NOT NULL DEFAULT 1.0,
    dedupe_key          TEXT UNIQUE,
    created_at          TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS ix_metrics_lookup ON financial_metrics(company_id, metric_name, fiscal_period, fiscal_year);

CREATE TABLE IF NOT EXISTS financial_events (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id        INTEGER NOT NULL REFERENCES companies(id),
    event_title       TEXT NOT NULL,
    event_category    TEXT NOT NULL,
    description       TEXT,
    event_date        TEXT,
    fiscal_year       INTEGER,
    source_document_id INTEGER REFERENCES documents(id),
    source_page       INTEGER,
    source_section    TEXT,
    evidence_text     TEXT,
    related_metrics   TEXT,               -- JSON array of metric names
    confidence        REAL NOT NULL DEFAULT 1.0,
    extraction_status TEXT NOT NULL DEFAULT 'extracted',  -- extracted|llm_extracted|failed
    dedupe_key        TEXT UNIQUE,
    created_at        TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS ix_events_timeline ON financial_events(company_id, fiscal_year, event_category);

CREATE TABLE IF NOT EXISTS event_relationships (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    source_event_id   INTEGER NOT NULL REFERENCES financial_events(id) ON DELETE CASCADE,
    target_event_id   INTEGER NOT NULL REFERENCES financial_events(id) ON DELETE CASCADE,
    relationship_type TEXT NOT NULL,      -- precedes|supports|contradicts|possible_cause|related
    explanation       TEXT,
    evidence_reference TEXT,
    confidence        REAL NOT NULL DEFAULT 0.5,
    created_at        TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(source_event_id, target_event_id, relationship_type)
);

CREATE TABLE IF NOT EXISTS management_statements (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id          INTEGER NOT NULL REFERENCES companies(id),
    document_id         INTEGER NOT NULL REFERENCES documents(id),
    statement_text      TEXT NOT NULL,
    statement_category  TEXT,            -- outlook|strategy|risk|capital_allocation
    publication_date    TEXT,
    expected_period     TEXT,
    source_page         INTEGER,
    source_section      TEXT,
    outcome_status      TEXT NOT NULL DEFAULT 'pending', -- pending|fulfilled|delayed|contradicted
    outcome_notes       TEXT,
    dedupe_key          TEXT UNIQUE,
    created_at          TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS investigations (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id       INTEGER NOT NULL REFERENCES companies(id),
    company_ids      TEXT,               -- JSON array of every company in context
    title            TEXT NOT NULL,
    research_question TEXT NOT NULL,
    status           TEXT NOT NULL DEFAULT 'pending',  -- pending|running|completed|failed
    context_tokens   INTEGER,
    output_tokens    INTEGER,
    error            TEXT,
    created_at       TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at       TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS investigation_messages (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    investigation_id    INTEGER NOT NULL REFERENCES investigations(id) ON DELETE CASCADE,
    role                TEXT NOT NULL,   -- user|assistant|system
    content             TEXT NOT NULL,
    structured_response TEXT,            -- JSON
    created_at          TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS evidence_references (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    investigation_id INTEGER NOT NULL REFERENCES investigations(id) ON DELETE CASCADE,
    claim_id         TEXT NOT NULL,
    document_id      INTEGER REFERENCES documents(id),
    page_number      INTEGER,
    section_heading  TEXT,
    supporting_text  TEXT,
    claim_type       TEXT NOT NULL,      -- FACT|CALCULATION|INFERENCE|CHECK
    validation_status TEXT NOT NULL DEFAULT 'unverified', -- verified|unverifiable|unsupported|contradictory
    validation_notes TEXT,
    created_at       TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS calculation_records (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    investigation_id INTEGER REFERENCES investigations(id) ON DELETE CASCADE,
    metric_name      TEXT NOT NULL,
    formula          TEXT NOT NULL,
    input_values     TEXT NOT NULL,      -- JSON
    calculated_value REAL,
    unit             TEXT,
    source_references TEXT,              -- JSON
    validation_status TEXT NOT NULL DEFAULT 'valid',
    created_at       TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS context_runs (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    investigation_id INTEGER NOT NULL REFERENCES investigations(id) ON DELETE CASCADE,
    model_name       TEXT NOT NULL,
    input_tokens     INTEGER,
    output_tokens    INTEGER,
    token_source     TEXT NOT NULL DEFAULT 'estimated', -- api|estimated
    context_budget   INTEGER,
    document_count   INTEGER,
    reporting_periods TEXT,              -- JSON array
    duration_ms      INTEGER,
    assembly_ms      INTEGER,
    response_ms      INTEGER,
    sources_meta     TEXT,               -- JSON: supplied sources with [S#] ids
    status           TEXT NOT NULL,
    error            TEXT,
    created_at       TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS ingestion_jobs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    job_type   TEXT NOT NULL,
    status     TEXT NOT NULL DEFAULT 'pending', -- pending|running|completed|failed
    payload    TEXT,
    result     TEXT,
    error      TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS benchmarks (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    name             TEXT NOT NULL,
    scenario         TEXT NOT NULL,       -- A..E
    question         TEXT NOT NULL,
    investigation_id INTEGER REFERENCES investigations(id),
    metrics          TEXT,               -- JSON
    status           TEXT NOT NULL DEFAULT 'pending',
    created_at       TEXT NOT NULL DEFAULT (datetime('now'))
);
