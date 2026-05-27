# CQC Audit Pipeline

**Automated compliance audits for UK care agencies -- 560+ agencies processed.**

A Python pipeline that scrapes public CQC inspection data, Companies House financials, and agency websites to generate rating-specific compliance audit reports for UK care agencies operating under the Single Assessment Framework.

---

## The Problem

UK care agencies face CQC inspections under the **Single Assessment Framework**, assessed across five key domains (Safe, Effective, Caring, Responsive, Well-Led). Manual compliance audits typically cost **£2,000-£5,000**, putting them out of reach for most smaller domiciliary care providers. The result: agencies go into inspections blind, unaware of the gaps inspectors will find.

This pipeline automates the research and report generation process, producing audit reports in minutes rather than weeks.

## How It Works

A 5-stage pipeline processes each agency end-to-end:

### Stage 1: Scrape CQC
Extract inspection ratings, regulation breaches, enforcement actions, inspector quotes, and areas for improvement from the CQC public API and website.

### Stage 2: Scrape Companies House
Download XHTML accounts filings and extract financial indicators: revenue, profit/loss, debt, net assets. Assess financial health with a 5-point scoring system.

### Stage 3: Scrape Agency Website
Check the agency's own website for contradictions with CQC data -- rating misrepresentation, unregistered service claims, missing CQC registration details.

### Stage 4: Parse Findings
Consolidate all scraped data into a structured `research.json` per agency, mapping findings to the CQC CORE framework.

### Stage 5: Generate Audit Report
Jinja2 templates produce rating-specific HTML audit reports with 2-pass QA validation ensuring accuracy and completeness.

## Features

- **CQC CORE Framework Mapping** -- all findings mapped to Safe, Effective, Caring, Responsive, Well-Led
- **4 Rating-Specific Templates** -- tailored reports for Inadequate, Requires Improvement, Good, and Outstanding agencies
- **Companies House Financial Analysis** -- automated extraction from iXBRL accounts with health scoring
- **Breach Detection** -- identifies regulation breaches and enforcement actions from CQC data
- **Contradiction Detection** -- cross-references agency website claims against CQC inspection findings
- **Batch Processing with Resume** -- process hundreds of agencies with automatic resume on failure
- **2-Pass QA Validation** -- structural and content validation ensures report accuracy

## Results

| Metric | Value |
|--------|-------|
| Agencies processed | 560+ |
| Template variants | 4 rating tiers |
| QA validation | 2-pass (structural + content) |
| Data sources | CQC API, CQC website, Companies House API, agency websites |
| CORE domains covered | 5/5 (Safe, Effective, Caring, Responsive, Well-Led) |

## Tech Stack

- **Python 3.10+**
- **BeautifulSoup4** -- HTML/XHTML parsing for CQC pages and Companies House accounts
- **Jinja2** -- templated audit report generation
- **Requests** -- HTTP client for API and web scraping
- **lxml** -- fast XML/HTML parser
- **python-dotenv** -- environment variable management

## Setup

### 1. Clone and install

```bash
git clone https://github.com/CoreAIManny/cqc-audit-pipeline.git
cd cqc-audit-pipeline
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Configure environment

```bash
cp .env.example .env
# Edit .env with your API keys
```

### 3. Run

```bash
# Process a single agency
python -m pipeline.run_pipeline single 1-123456789

# Batch process homecare agencies in London
python -m pipeline.run_pipeline batch --service-type "Homecare agencies" --region London --limit 50

# Skip specific stages
python -m pipeline.run_pipeline single 1-123456789 --skip financial website

# Verbose logging
python -m pipeline.run_pipeline -v batch --limit 10
```

## Configuration

| Environment Variable | Required | Description |
|---------------------|----------|-------------|
| `COMPANIES_HOUSE_API_KEY` | Yes | Companies House API key ([register here](https://developer.company-information.service.gov.uk/)) |
| `FIRECRAWL_API_KEY` | No | Firecrawl API key for JS-rendered pages (falls back to direct scrape) |
| `OPENAI_API_KEY` | No | OpenAI key (for future NLP enrichment) |
| `CONTACT_EMAIL` | No | Email displayed in reports |
| `BOOKING_URL` | No | Booking link displayed in reports |
| `COMPANY_NAME` | No | Company name displayed in reports |
| `BATCH_SIZE` | No | Batch processing size (default: 50) |
| `REQUEST_DELAY` | No | Seconds between requests (default: 1.0) |
| `MAX_RETRIES` | No | Max retry attempts (default: 3) |
| `RESUME_ON_FAILURE` | No | Continue batch on single failure (default: true) |

## Project Structure

```
cqc-audit-pipeline/
├── pipeline/
│   ├── __init__.py              # Package init
│   ├── config.py                # Configuration and environment variables
│   ├── scrape_cqc.py            # Stage 1: CQC API + website scraping
│   ├── scrape_ch.py             # Stage 2: Companies House financial extraction
│   ├── scrape_website.py        # Stage 3: Agency website contradiction detection
│   ├── parse_findings.py        # Stage 4: Data consolidation into research.json
│   ├── generate_audit.py        # Stage 5: Jinja2 report generation
│   ├── qa_validate.py           # 2-pass QA validation
│   └── run_pipeline.py          # Pipeline orchestrator and CLI
├── templates/
│   ├── audit_inadequate.j2      # Inadequate rating template
│   ├── audit_requires_improvement.j2  # RI rating template
│   ├── audit_good.j2            # Good rating template
│   └── audit_outstanding.j2     # Outstanding rating template
├── data/                        # Scraped data (gitignored)
├── output/                      # Generated reports (gitignored)
├── .env.example                 # Environment variable template
├── .gitignore
├── requirements.txt
├── LICENSE
└── README.md
```

## How CQC Ratings Work

The Care Quality Commission rates services across five key questions (the **CORE** framework):

| Domain | Key Question |
|--------|-------------|
| **Safe** | Are people protected from abuse and avoidable harm? |
| **Effective** | Does care achieve good outcomes and promote quality of life? |
| **Caring** | Do staff treat people with compassion, kindness, and respect? |
| **Responsive** | Are services organised to meet people's needs? |
| **Well-Led** | Does leadership ensure high-quality, person-centred care? |

Each domain receives one of four ratings: **Outstanding**, **Good**, **Requires Improvement**, or **Inadequate**. These are combined into an overall rating.

## License

Apache License 2.0 -- see [LICENSE](LICENSE) for details.
