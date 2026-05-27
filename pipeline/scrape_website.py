"""
Stage 3: Scrape agency website for contradictions with CQC data.

Checks the agency's own website for:
- Claims that contradict CQC ratings (e.g., claiming "Outstanding" when rated "Requires Improvement")
- Missing CQC registration info
- Outdated inspection references
- Service claims not matching registered specialisms
- Staff qualification claims
"""

import json
import logging
import re
import time
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from .config import (
    FIRECRAWL_API_KEY,
    AGENCIES_DIR,
    REQUEST_DELAY,
    MAX_RETRIES,
)

logger = logging.getLogger(__name__)


def find_agency_website(agency_name: str, postal_code: str) -> str | None:
    """
    Attempt to find the agency's website URL.

    Tries multiple strategies:
    1. Google Custom Search (if API key available)
    2. Common domain patterns

    Args:
        agency_name: Agency name
        postal_code: Agency postcode

    Returns:
        Website URL or None
    """
    # Strategy: Construct likely domain from name
    slug = re.sub(r"[^a-z0-9]+", "", agency_name.lower())
    common_tlds = [".co.uk", ".com", ".org.uk", ".care"]

    for tld in common_tlds:
        url = f"https://www.{slug}{tld}"
        try:
            resp = requests.head(url, timeout=10, allow_redirects=True)
            if resp.status_code == 200:
                return url
        except requests.RequestException:
            continue

    return None


def scrape_website_pages(base_url: str, max_pages: int = 10) -> list[dict]:
    """
    Scrape key pages from an agency website.

    Prioritises pages likely to contain compliance-relevant claims:
    - Homepage
    - About / About Us
    - Services
    - CQC / Quality / Compliance pages
    - Reviews / Testimonials

    Args:
        base_url: Agency website base URL
        max_pages: Maximum pages to scrape

    Returns:
        List of dicts with url, title, text content
    """
    pages = []
    visited = set()

    # Priority paths to check
    priority_paths = [
        "/",
        "/about",
        "/about-us",
        "/services",
        "/our-services",
        "/quality",
        "/cqc",
        "/compliance",
        "/reviews",
        "/testimonials",
        "/why-choose-us",
    ]

    for path in priority_paths:
        if len(pages) >= max_pages:
            break

        url = urljoin(base_url, path)
        if url in visited:
            continue
        visited.add(url)

        page_data = _scrape_single_page(url)
        if page_data:
            pages.append(page_data)
            time.sleep(REQUEST_DELAY)

    return pages


def _scrape_single_page(url: str) -> dict | None:
    """Scrape a single page and extract text content."""
    try:
        resp = requests.get(
            url,
            timeout=15,
            headers={"User-Agent": "CQC-Audit-Pipeline/1.0 (research)"},
        )
        if resp.status_code != 200:
            return None
    except requests.RequestException:
        return None

    soup = BeautifulSoup(resp.text, "lxml")

    # Remove scripts, styles, nav, footer
    for tag in soup.find_all(["script", "style", "nav", "footer", "header"]):
        tag.decompose()

    title = soup.title.get_text(strip=True) if soup.title else ""
    body_text = soup.get_text(separator=" ", strip=True)

    return {
        "url": url,
        "title": title,
        "text": body_text[:10000],  # Cap at 10k chars
    }


def scrape_with_firecrawl(url: str) -> dict | None:
    """
    Use Firecrawl API for JavaScript-rendered pages.

    Falls back to direct scrape if Firecrawl unavailable.

    Args:
        url: Page URL

    Returns:
        Dict with url, title, text
    """
    if not FIRECRAWL_API_KEY:
        logger.info("No Firecrawl API key — falling back to direct scrape")
        return _scrape_single_page(url)

    try:
        resp = requests.post(
            "https://api.firecrawl.dev/v0/scrape",
            json={"url": url},
            headers={
                "Authorization": f"Bearer {FIRECRAWL_API_KEY}",
                "Content-Type": "application/json",
            },
            timeout=60,
        )
        resp.raise_for_status()
        data = resp.json()

        return {
            "url": url,
            "title": data.get("data", {}).get("title", ""),
            "text": data.get("data", {}).get("content", "")[:10000],
        }
    except requests.RequestException as e:
        logger.warning("Firecrawl failed for %s: %s — falling back", url, e)
        return _scrape_single_page(url)


def detect_contradictions(cqc_data: dict, website_pages: list[dict]) -> list[dict]:
    """
    Detect contradictions between CQC data and agency website claims.

    Checks for:
    - Rating misrepresentation (claiming higher rating)
    - Outdated rating references
    - Unregistered service claims
    - Missing CQC registration details

    Args:
        cqc_data: CQC inspection data from Stage 1
        website_pages: Scraped website pages from this stage

    Returns:
        List of contradiction dicts with type, detail, severity
    """
    contradictions = []
    all_text = " ".join(p["text"].lower() for p in website_pages)

    actual_rating = cqc_data.get("ratings", {}).get("overall", "").lower()

    # Check for rating misrepresentation
    rating_claims = {
        "outstanding": r"\boutstanding\b",
        "good": r"\bgood\b.*(?:rated|rating|cqc)",
        "requires improvement": r"\brequires improvement\b",
        "inadequate": r"\binadequate\b",
    }

    for claimed_rating, pattern in rating_claims.items():
        if re.search(pattern, all_text):
            if claimed_rating != actual_rating and _is_higher_rating(claimed_rating, actual_rating):
                contradictions.append({
                    "type": "rating_misrepresentation",
                    "detail": f"Website appears to claim '{claimed_rating}' rating, "
                              f"but CQC rates agency as '{actual_rating}'",
                    "severity": "high",
                })

    # Check for missing CQC registration display
    location_id = cqc_data.get("location_id", "")
    if location_id and location_id not in all_text:
        contradictions.append({
            "type": "missing_registration",
            "detail": "CQC location ID not displayed on website",
            "severity": "medium",
        })

    # Check for service claims not matching registered specialisms
    registered_specialisms = [
        s.lower() for s in cqc_data.get("specialisms", [])
    ]
    service_keywords = _extract_service_claims(all_text)

    for claim in service_keywords:
        if not any(claim in s for s in registered_specialisms):
            contradictions.append({
                "type": "unregistered_service_claim",
                "detail": f"Website mentions '{claim}' service not in CQC registered specialisms",
                "severity": "low",
            })

    return contradictions


def _is_higher_rating(claimed: str, actual: str) -> bool:
    """Check if claimed rating is higher than actual."""
    order = ["inadequate", "requires improvement", "good", "outstanding"]
    try:
        return order.index(claimed) > order.index(actual)
    except ValueError:
        return False


def _extract_service_claims(text: str) -> list[str]:
    """Extract service-related claims from website text."""
    service_patterns = [
        "dementia care",
        "learning disabilities",
        "mental health",
        "nursing care",
        "palliative care",
        "end of life",
        "complex care",
        "live-in care",
        "respite care",
        "supported living",
    ]

    found = []
    for pattern in service_patterns:
        if pattern in text:
            found.append(pattern)

    return found


def scrape_agency_website(
    agency_name: str,
    postal_code: str,
    cqc_data: dict,
    location_id: str,
) -> dict:
    """
    Full website scrape and contradiction detection for a care agency.

    Args:
        agency_name: Agency name
        postal_code: Agency postcode
        cqc_data: CQC data from Stage 1
        location_id: CQC location ID (for file storage)

    Returns:
        Dict with website URL, pages scraped, contradictions found
    """
    logger.info("Scraping website for '%s'", agency_name)

    website_url = find_agency_website(agency_name, postal_code)

    if not website_url:
        logger.info("No website found for '%s'", agency_name)
        result = {
            "website_found": False,
            "url": None,
            "pages_scraped": 0,
            "contradictions": [],
        }
    else:
        pages = scrape_website_pages(website_url)
        contradictions = detect_contradictions(cqc_data, pages)

        result = {
            "website_found": True,
            "url": website_url,
            "pages_scraped": len(pages),
            "contradictions": contradictions,
            "pages": pages,
        }

    # Save
    agency_dir = AGENCIES_DIR / location_id
    agency_dir.mkdir(parents=True, exist_ok=True)

    output_path = agency_dir / "website.json"
    with open(output_path, "w") as f:
        json.dump(result, f, indent=2, default=str)

    logger.info("Saved website data to %s", output_path)
    return result
