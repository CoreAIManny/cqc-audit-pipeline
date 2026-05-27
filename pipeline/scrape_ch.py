"""
Stage 2: Scrape Companies House financial data.

Downloads XHTML accounts and extracts:
- Revenue / turnover
- Profit / loss
- Total debt and liabilities
- Net assets
- Filing history and dormancy indicators
- Director information
"""

import json
import logging
import re
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup

from .config import (
    COMPANIES_HOUSE_API_KEY,
    AGENCIES_DIR,
    REQUEST_DELAY,
    MAX_RETRIES,
)

logger = logging.getLogger(__name__)

CH_API_BASE = "https://api.company-information.service.gov.uk"


def search_company(company_name: str) -> list[dict]:
    """
    Search Companies House for a company by name.

    Args:
        company_name: Company name to search

    Returns:
        List of matching company dicts
    """
    if not COMPANIES_HOUSE_API_KEY:
        logger.warning("COMPANIES_HOUSE_API_KEY not set — skipping CH search")
        return []

    url = f"{CH_API_BASE}/search/companies"
    params = {"q": company_name, "items_per_page": 5}

    try:
        resp = requests.get(
            url,
            params=params,
            auth=(COMPANIES_HOUSE_API_KEY, ""),
            timeout=30,
        )
        resp.raise_for_status()
        return resp.json().get("items", [])
    except requests.RequestException as e:
        logger.error("CH search failed for '%s': %s", company_name, e)
        return []


def get_company_profile(company_number: str) -> dict:
    """
    Fetch company profile from Companies House API.

    Args:
        company_number: 8-digit Companies House number

    Returns:
        Company profile dict
    """
    if not COMPANIES_HOUSE_API_KEY:
        return {}

    url = f"{CH_API_BASE}/company/{company_number}"

    for attempt in range(MAX_RETRIES):
        try:
            resp = requests.get(
                url,
                auth=(COMPANIES_HOUSE_API_KEY, ""),
                timeout=30,
            )
            resp.raise_for_status()
            return resp.json()
        except requests.RequestException as e:
            logger.warning("Attempt %d for company %s: %s", attempt + 1, company_number, e)
            if attempt < MAX_RETRIES - 1:
                time.sleep(REQUEST_DELAY * (attempt + 1))

    return {}


def get_filing_history(company_number: str, category: str = "accounts") -> list[dict]:
    """
    Fetch filing history, filtered by category.

    Args:
        company_number: Companies House number
        category: Filing category filter (e.g., 'accounts', 'confirmation-statement')

    Returns:
        List of filing dicts
    """
    if not COMPANIES_HOUSE_API_KEY:
        return []

    url = f"{CH_API_BASE}/company/{company_number}/filing-history"
    params = {"category": category, "items_per_page": 10}

    try:
        resp = requests.get(
            url,
            params=params,
            auth=(COMPANIES_HOUSE_API_KEY, ""),
            timeout=30,
        )
        resp.raise_for_status()
        return resp.json().get("items", [])
    except requests.RequestException as e:
        logger.error("Filing history failed for %s: %s", company_number, e)
        return []


def download_xhtml_accounts(company_number: str, transaction_id: str) -> str | None:
    """
    Download XHTML accounts document from Companies House.

    Args:
        company_number: Companies House number
        transaction_id: Filing transaction ID

    Returns:
        XHTML content string, or None on failure
    """
    if not COMPANIES_HOUSE_API_KEY:
        return None

    url = f"{CH_API_BASE}/company/{company_number}/filing-history/{transaction_id}/document"

    try:
        resp = requests.get(
            url,
            auth=(COMPANIES_HOUSE_API_KEY, ""),
            headers={"Accept": "application/xhtml+xml"},
            timeout=60,
            allow_redirects=True,
        )
        resp.raise_for_status()
        return resp.text
    except requests.RequestException as e:
        logger.error("XHTML download failed for %s/%s: %s", company_number, transaction_id, e)
        return None


def extract_financials(xhtml_content: str) -> dict:
    """
    Parse XHTML accounts to extract key financial indicators.

    Extracts:
    - Turnover / revenue
    - Gross / net profit
    - Total assets and liabilities
    - Net assets / net worth
    - Creditors due within 1 year

    Args:
        xhtml_content: Raw XHTML string from Companies House

    Returns:
        Dict of financial indicators
    """
    soup = BeautifulSoup(xhtml_content, "lxml")
    financials = {
        "turnover": None,
        "gross_profit": None,
        "net_profit": None,
        "total_assets": None,
        "total_liabilities": None,
        "net_assets": None,
        "creditors_within_year": None,
        "cash_at_bank": None,
    }

    # iXBRL tags commonly used in UK micro/small accounts
    tag_mapping = {
        "turnover": ["uk-gaap:TurnoverRevenue", "uk-gaap:Turnover"],
        "gross_profit": ["uk-gaap:GrossProfit"],
        "net_profit": ["uk-gaap:ProfitLossOnOrdinaryActivitiesBeforeTax"],
        "total_assets": ["uk-gaap:TotalAssets", "uk-gaap:FixedAssets"],
        "total_liabilities": ["uk-gaap:TotalLiabilities", "uk-gaap:Liabilities"],
        "net_assets": ["uk-gaap:NetAssetsLiabilities", "uk-gaap:NetCurrentAssetsLiabilities"],
        "creditors_within_year": ["uk-gaap:CreditorsDueWithinOneYear"],
        "cash_at_bank": ["uk-gaap:CashBankInHand"],
    }

    for field, tags in tag_mapping.items():
        for tag_name in tags:
            elements = soup.find_all(attrs={"name": tag_name})
            if not elements:
                # Try ix:nonFraction elements
                elements = soup.find_all("ix:nonfraction", attrs={"name": tag_name})

            if elements:
                # Take the most recent value (last in document)
                value_text = elements[-1].get_text(strip=True)
                value = _parse_currency(value_text)
                if value is not None:
                    financials[field] = value
                    break

    return financials


def _parse_currency(text: str) -> float | None:
    """Parse a currency string into a float value."""
    if not text:
        return None

    # Remove currency symbols, commas, spaces
    cleaned = re.sub(r"[£$,\s]", "", text)

    # Handle parentheses for negative numbers
    if cleaned.startswith("(") and cleaned.endswith(")"):
        cleaned = "-" + cleaned[1:-1]

    try:
        return float(cleaned)
    except ValueError:
        return None


def assess_financial_health(financials: dict) -> dict:
    """
    Produce a financial health assessment from extracted numbers.

    Returns:
        Dict with health_score (1-5), risk_flags, and summary
    """
    risk_flags = []
    score = 3  # neutral baseline

    turnover = financials.get("turnover")
    net_profit = financials.get("net_profit")
    net_assets = financials.get("net_assets")
    creditors = financials.get("creditors_within_year")

    # Profitability check
    if net_profit is not None:
        if net_profit < 0:
            risk_flags.append("Operating at a loss")
            score -= 1
        elif turnover and net_profit / turnover < 0.05:
            risk_flags.append("Very thin profit margins (<5%)")

    # Solvency check
    if net_assets is not None and net_assets < 0:
        risk_flags.append("Negative net assets — potential insolvency risk")
        score -= 1

    # Creditor pressure
    if creditors is not None and turnover is not None and turnover > 0:
        ratio = creditors / turnover
        if ratio > 0.5:
            risk_flags.append("High creditor pressure (>50% of turnover)")
            score -= 1

    # Micro-entity check (turnover < £632k threshold)
    if turnover is not None and turnover < 632000:
        risk_flags.append("Micro-entity — limited financial disclosure")

    score = max(1, min(5, score))

    return {
        "health_score": score,
        "risk_flags": risk_flags,
        "summary": _health_summary(score),
    }


def _health_summary(score: int) -> str:
    """Map health score to a human-readable summary."""
    summaries = {
        1: "Significant financial concerns identified",
        2: "Some financial risks present",
        3: "Financial position appears stable",
        4: "Healthy financial indicators",
        5: "Strong financial position",
    }
    return summaries.get(score, "Unable to assess")


def scrape_company(company_name: str, location_id: str) -> dict:
    """
    Full Companies House scrape for a care agency.

    Args:
        company_name: Agency/provider company name
        location_id: CQC location ID (for file storage)

    Returns:
        Dict with company profile, financials, and health assessment
    """
    logger.info("Scraping Companies House for '%s'", company_name)

    # Search for company
    results = search_company(company_name)
    if not results:
        logger.warning("No CH results for '%s'", company_name)
        return {"found": False}

    # Take best match
    company = results[0]
    company_number = company.get("company_number", "")

    # Get profile
    profile = get_company_profile(company_number)
    time.sleep(REQUEST_DELAY)

    # Get latest accounts filing
    filings = get_filing_history(company_number, category="accounts")
    time.sleep(REQUEST_DELAY)

    financials = {}
    health = {}

    if filings:
        latest = filings[0]
        transaction_id = latest.get("transaction_id", "")

        if transaction_id:
            xhtml = download_xhtml_accounts(company_number, transaction_id)
            if xhtml:
                financials = extract_financials(xhtml)
                health = assess_financial_health(financials)

    result = {
        "found": True,
        "company_number": company_number,
        "company_name": profile.get("company_name", company_name),
        "company_status": profile.get("company_status", ""),
        "incorporation_date": profile.get("date_of_creation", ""),
        "sic_codes": profile.get("sic_codes", []),
        "registered_office": profile.get("registered_office_address", {}),
        "accounts_overdue": profile.get("accounts", {}).get("overdue", False),
        "financials": financials,
        "financial_health": health,
    }

    # Save
    agency_dir = AGENCIES_DIR / location_id
    agency_dir.mkdir(parents=True, exist_ok=True)

    output_path = agency_dir / "companies_house.json"
    with open(output_path, "w") as f:
        json.dump(result, f, indent=2, default=str)

    logger.info("Saved CH data to %s", output_path)
    return result
