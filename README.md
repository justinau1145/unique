# Wealth Graph Case Study - Parts 1-4

A single comman Python and SQLite pipeline for measuring the SEC Form D coverage gap, enriching users with public sources, and classifying the sample.

## Run

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python3 run.py
```

Before making live SEC requests, set:
- `SEC_USER_AGENT`: Compliant SEC EDGAR header (`"YourName your@email.com"`).

Optional environment variables:
- `WG_SAMPLE_SIZE`: Form D sample size (default `250`).
- `WG_LOOKBACK_DAYS`: Lookback window in days (default `548`, 18 months).

The run downloads a reproducible Form D sample, then collects SEC submissions, New York Department of State registry records, and verified issuer websites. Requests and raw responses are cached in SQLite (`data/wealth_graph.db`) with source URLs and retreival timestamps. SEC records were matched by CIK. 

Outputs:
- `data/coverage_report.md`: Part 1 sample and coverage metrics
- `data/labeled_50.csv`: hand-reviewed Part 3 labels with SEC evidence URLs
- `data/classification_report.md`: per-category precision/recall against those labels
- `data/scored_30.csv`: 30 distinct named people from issuers classified as operating companies

The rule-based classifier uses Form D industry, exemptions, entity type and issuer name, plus public
SEC and website signals. The state registry covers New York issuers only and reports registration
details, not beneficial ownership. The main classification weakness is distinguishing genuine
operating issuers from investment or holding vehicles when public records are sparse.

The rule based classifier uses Form D industry, exemptions, entity type, and issuer name. It also uses public SEC and website signals. The state registry covers New York issuers only and reports registration details, not beneficial ownership. The main classification weakness is separating genuine operating issuers from investment or holding vehicles when public records are sparse.

Part 4 deliberately marks wealth as not estimable, liquidity as unknown, and introductions as weak unless the collected evidence supports stronger claims. Form D fundraising amounts are not treated as an individual's wealth.

Most likely issues are SEC rate limits/filing-format changes, issuer-name matching against state registry records, and company homepages that block automated requests or render content with JavaScript.
