"""
Stage 1: Scrape CQC inspection data for care agencies.

Uses the public CQC API and website to extract:
- Overall and per-domain ratings (Safe, Effective, Caring, Responsive, Well-Led)
- Inspection dates and type
- Breach findings and enforcement actions
- Inspector quotes and key findings
- Registration details (service type, specialisms, registered manager)
"""

import json
import logging
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup

from .config import (
    CQC_API_BASE,
    AGENCIES_DIR,
    REQUEST_DELAY,
    MAX_RETRIES,
    CORE_DOMAINS,
)

logger = logging.getLogger(__name__)


def fetch_provider_list(service_type: str = "Homecare agencies", region: str = None) -> list[dict]:
    """
    Fetch list of care providers from the CQC public API.

    Args:
        service_type: CQC service type filter (e.g., 'Homecare agencies',
                      'Residential homes', 'Nursing homes')
        region: Optional region filter (e.g., 'London', 'South East')

    Returns:
        List of provider dicts with locationId, name, postalCode
    """
    providers = []
    page = 1
    per_page = 500

    while True:
        params = {
            "page": page,
            "perPage": per_page,
            "serviceType": service_type,
        }
        if region:
            params["region"] = region

        try:
            resp = requests.get(
                f"{CQC_API_BASE}/locations",
                params=params,
                timeout=30,
            )
            resp.raise_for_status()
            data = resp.json()
        except requests.RequestException as e:
            logger.error("CQC API request failed (page %d): %s", page, e)
            break

        locations = data.get("locations", [])
        if not locations:
            break

        providers.extend(locations)
        logger.info("Fetched page %d — %d locations", page, len(locations))

        if len(locations) < per_page:
            break

        page += 1
        time.sleep(REQUEST_DELAY)

    logger.info("Total providers fetched: %d", len(providers))
    return providers


def scrape_location_detail(location_id: str) -> dict:
    """
    Scrape detailed inspection data for a single CQC location.

    Args:
        location_id: CQC location ID (e.g., '1-123456789')

    Returns:
        Dict containing ratings, breaches, inspection details
    """
    url = f"{CQC_API_BASE}/locations/{location_id}"

    for attempt in range(MAX_RETRIES):
        try:
            resp = requests.get(url, timeout=30)
            resp.raise_for_status()
            data = resp.json()
            break
        except requests.RequestException as e:
            logger.warning("Attempt %d failed for %s: %s", attempt + 1, location_id, e)
            if attempt < MAX_RETRIES - 1:
                time.sleep(REQUEST_DELAY * (attempt + 1))
            else:
                logger.error("All retries exhausted for %s", location_id)
                return {}

    result = {
        "location_id": location_id,
        "name": data.get("name", ""),
        "provider_id": data.get("providerId", ""),
        "type": data.get("type", []),
        "postal_code": data.get("postalCode", ""),
        "region": data.get("region", ""),
        "registration_status": data.get("registrationStatus", ""),
        "registered_manager": data.get("registeredManager", {}).get("name", ""),
        "specialisms": [s.get("name", "") for s in data.get("specialisms", [])],
        "ratings": _extract_ratings(data),
        "inspection_dates": _extract_inspection_dates(data),
        "reports": _extract_report_urls(data),
    }

    return result


def _extract_ratings(data: dict) -> dict:
    """Extract current and historical ratings per CORE domain."""
    ratings = {"overall": None, "domains": {}}

    current = data.get("currentRatings", {}).get("overall", {})
    ratings["overall"] = current.get("rating", "Not yet rated")

    for report in data.get("currentRatings", {}).get("reportRatings", []):
        for key_question in report.get("keyQuestionRatings", []):
            domain = key_question.get("name", "")
            if domain in CORE_DOMAINS:
                ratings["domains"][domain] = key_question.get("rating", "Not rated")

    return ratings


def _extract_inspection_dates(data: dict) -> list[dict]:
    """Extract inspection dates and types."""
    dates = []
    for inspection in data.get("inspectionDates", []):
        dates.append({
            "date": inspection.get("date", ""),
            "type": inspection.get("type", ""),
        })
    return dates


def _extract_report_urls(data: dict) -> list[str]:
    """Extract URLs to full inspection report PDFs."""
    return [
        report.get("reportUri", "")
        for report in data.get("reports", [])
        if report.get("reportUri")
    ]


def scrape_inspection_page(location_id: str) -> dict:
    """
    Scrape the CQC website HTML for richer data not in the API:
    - Inspector quotes
    - Specific breach descriptions
    - Enforcement actions
    - Areas for improvement

    Args:
        location_id: CQC location ID

    Returns:
        Dict with breaches, quotes, enforcement_actions, improvements
    """
    url = f"https://www.cqc.org.uk/location/{location_id}"

    try:
        resp = requests.get(url, timeout=30, headers={
            "User-Agent": "CQC-Audit-Pipeline/1.0 (research)"
        })
        resp.raise_for_status()
    except requests.RequestException as e:
        logger.error("Failed to scrape CQC page for %s: %s", location_id, e)
        return {"breaches": [], "quotes": [], "enforcement_actions": [], "improvements": []}

    soup = BeautifulSoup(resp.text, "lxml")

    return {
        "breaches": _extract_breaches(soup),
        "quotes": _extract_inspector_quotes(soup),
        "enforcement_actions": _extract_enforcement(soup),
        "improvements": _extract_improvements(soup),
    }


def _extract_breaches(soup: BeautifulSoup) -> list[dict]:
    """Extract regulation breaches from inspection page."""
    breaches = []
    breach_sections = soup.find_all("div", class_="breach")

    for section in breach_sections:
        regulation = section.find("h3")
        description = section.find("p")
        breaches.append({
            "regulation": regulation.get_text(strip=True) if regulation else "",
            "description": description.get_text(strip=True) if description else "",
        })

    return breaches


def _extract_inspector_quotes(soup: BeautifulSoup) -> list[dict]:
    """Extract notable inspector quotes per domain."""
    quotes = []
    quote_elements = soup.find_all("blockquote")

    for quote in quote_elements:
        parent_section = quote.find_parent("section")
        domain = ""
        if parent_section:
            heading = parent_section.find(["h2", "h3"])
            if heading:
                domain = heading.get_text(strip=True)

        quotes.append({
            "domain": domain,
            "text": quote.get_text(strip=True),
        })

    return quotes


def _extract_enforcement(soup: BeautifulSoup) -> list[str]:
    """Extract enforcement actions taken."""
    actions = []
    enforcement_div = soup.find("div", class_="enforcement-action")

    if enforcement_div:
        items = enforcement_div.find_all("li")
        actions = [item.get_text(strip=True) for item in items]

    return actions


def _extract_improvements(soup: BeautifulSoup) -> list[dict]:
    """Extract areas where improvement is required."""
    improvements = []
    improvement_sections = soup.find_all("div", class_="area-for-improvement")

    for section in improvement_sections:
        domain = ""
        heading = section.find_parent("section")
        if heading:
            h = heading.find(["h2", "h3"])
            if h:
                domain = h.get_text(strip=True)

        description = section.find("p")
        improvements.append({
            "domain": domain,
            "description": description.get_text(strip=True) if description else "",
        })

    return improvements


def scrape_agency(location_id: str) -> dict:
    """
    Full CQC scrape for a single agency — combines API + web scrape.
    Saves result to data/agencies/{location_id}/cqc.json

    Args:
        location_id: CQC location ID

    Returns:
        Combined CQC data dict
    """
    logger.info("Scraping CQC data for %s", location_id)

    # API data
    detail = scrape_location_detail(location_id)
    if not detail:
        return {}

    # Web scrape for richer data
    time.sleep(REQUEST_DELAY)
    page_data = scrape_inspection_page(location_id)

    # Merge
    detail.update(page_data)

    # Save
    agency_dir = AGENCIES_DIR / location_id
    agency_dir.mkdir(parents=True, exist_ok=True)

    output_path = agency_dir / "cqc.json"
    with open(output_path, "w") as f:
        json.dump(detail, f, indent=2, default=str)

    logger.info("Saved CQC data to %s", output_path)
    return detail
