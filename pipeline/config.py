"""
Pipeline configuration — all secrets loaded from environment variables.
"""

import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

# ── API Keys ──────────────────────────────────────────────────────────────
CQC_API_BASE = "https://api.cqc.org.uk/public/v1"
COMPANIES_HOUSE_API_KEY = os.getenv("COMPANIES_HOUSE_API_KEY", "")
FIRECRAWL_API_KEY = os.getenv("FIRECRAWL_API_KEY", "")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")

# ── Paths ─────────────────────────────────────────────────────────────────
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
OUTPUT_DIR = BASE_DIR / "output"
TEMPLATES_DIR = BASE_DIR / "templates"
AGENCIES_DIR = DATA_DIR / "agencies"

# Ensure directories exist
for d in [DATA_DIR, OUTPUT_DIR, AGENCIES_DIR]:
    d.mkdir(parents=True, exist_ok=True)

# ── CQC CORE Framework ───────────────────────────────────────────────────
# The five key questions CQC inspects against (public domain)
CORE_DOMAINS = [
    "Safe",
    "Effective",
    "Caring",
    "Responsive",
    "Well-Led",
]

# Rating classifications used by CQC (public domain)
RATINGS = ["Outstanding", "Good", "Requires Improvement", "Inadequate"]

# ── Pipeline Settings ─────────────────────────────────────────────────────
BATCH_SIZE = int(os.getenv("BATCH_SIZE", "50"))
REQUEST_DELAY = float(os.getenv("REQUEST_DELAY", "1.0"))  # seconds between requests
MAX_RETRIES = int(os.getenv("MAX_RETRIES", "3"))
RESUME_ON_FAILURE = os.getenv("RESUME_ON_FAILURE", "true").lower() == "true"

# ── Audit Report Settings ────────────────────────────────────────────────
CONTACT_EMAIL = os.getenv("CONTACT_EMAIL", "hello@example.com")
BOOKING_URL = os.getenv("BOOKING_URL", "https://calendly.com/your-link")
COMPANY_NAME = os.getenv("COMPANY_NAME", "Your Company")
