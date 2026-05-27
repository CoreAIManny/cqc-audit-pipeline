"""
Stage 4: Parse and consolidate all scraped data into structured findings.

Combines CQC, Companies House, and website data into a single
research.json per agency, ready for audit report generation.
"""

import json
import logging
from datetime import datetime
from pathlib import Path

from .config import AGENCIES_DIR, CORE_DOMAINS, RATINGS

logger = logging.getLogger(__name__)


def load_agency_data(location_id: str) -> dict:
    """
    Load all scraped data files for a single agency.

    Args:
        location_id: CQC location ID

    Returns:
        Dict with cqc, companies_house, and website data
    """
    agency_dir = AGENCIES_DIR / location_id
    data = {}

    for filename in ["cqc.json", "companies_house.json", "website.json"]:
        filepath = agency_dir / filename
        if filepath.exists():
            with open(filepath) as f:
                data[filename.replace(".json", "")] = json.load(f)
        else:
            logger.warning("Missing %s for %s", filename, location_id)
            data[filename.replace(".json", "")] = {}

    return data


def classify_rating_tier(overall_rating: str) -> str:
    """
    Classify agency into audit template tier based on overall rating.

    Returns:
        One of: 'inadequate', 'requires_improvement', 'good', 'outstanding'
    """
    mapping = {
        "Inadequate": "inadequate",
        "Requires Improvement": "requires_improvement",
        "Requires improvement": "requires_improvement",
        "Good": "good",
        "Outstanding": "outstanding",
    }
    return mapping.get(overall_rating, "good")  # default to 'good' if unknown


def extract_domain_findings(cqc_data: dict) -> list[dict]:
    """
    Extract per-domain findings for the CORE framework.

    For each of the 5 CQC domains, produces:
    - Domain name and rating
    - Key breaches (if any)
    - Inspector quotes
    - Areas for improvement

    Args:
        cqc_data: CQC inspection data

    Returns:
        List of domain finding dicts
    """
    domains = []
    ratings = cqc_data.get("ratings", {}).get("domains", {})
    breaches = cqc_data.get("breaches", [])
    quotes = cqc_data.get("quotes", [])
    improvements = cqc_data.get("improvements", [])

    for domain in CORE_DOMAINS:
        domain_rating = ratings.get(domain, "Not rated")

        # Filter breaches for this domain
        domain_breaches = [
            b for b in breaches
            if domain.lower() in b.get("regulation", "").lower()
            or domain.lower() in b.get("description", "").lower()
        ]

        # Filter quotes for this domain
        domain_quotes = [
            q for q in quotes
            if domain.lower() in q.get("domain", "").lower()
        ]

        # Filter improvements for this domain
        domain_improvements = [
            i for i in improvements
            if domain.lower() in i.get("domain", "").lower()
        ]

        domains.append({
            "domain": domain,
            "rating": domain_rating,
            "breaches": domain_breaches,
            "inspector_quotes": domain_quotes,
            "improvements_required": domain_improvements,
            "breach_count": len(domain_breaches),
        })

    return domains


def extract_risk_indicators(data: dict) -> list[dict]:
    """
    Consolidate risk indicators from all data sources.

    Args:
        data: Combined agency data (cqc + companies_house + website)

    Returns:
        List of risk indicator dicts with source, type, detail, severity
    """
    risks = []

    # CQC risks
    cqc = data.get("cqc", {})
    overall = cqc.get("ratings", {}).get("overall", "")

    if overall in ["Inadequate", "Requires Improvement"]:
        risks.append({
            "source": "CQC",
            "type": "rating",
            "detail": f"Current overall rating: {overall}",
            "severity": "high" if overall == "Inadequate" else "medium",
        })

    breaches = cqc.get("breaches", [])
    if breaches:
        risks.append({
            "source": "CQC",
            "type": "breaches",
            "detail": f"{len(breaches)} regulation breach(es) identified",
            "severity": "high",
        })

    enforcement = cqc.get("enforcement_actions", [])
    if enforcement:
        risks.append({
            "source": "CQC",
            "type": "enforcement",
            "detail": f"{len(enforcement)} enforcement action(s) taken",
            "severity": "critical",
        })

    # Companies House risks
    ch = data.get("companies_house", {})
    if ch.get("found"):
        health = ch.get("financial_health", {})
        for flag in health.get("risk_flags", []):
            risks.append({
                "source": "Companies House",
                "type": "financial",
                "detail": flag,
                "severity": "medium",
            })

        if ch.get("accounts_overdue"):
            risks.append({
                "source": "Companies House",
                "type": "accounts_overdue",
                "detail": "Company accounts are overdue at Companies House",
                "severity": "high",
            })

    # Website risks
    website = data.get("website", {})
    for contradiction in website.get("contradictions", []):
        risks.append({
            "source": "Website",
            "type": contradiction["type"],
            "detail": contradiction["detail"],
            "severity": contradiction["severity"],
        })

    # Sort by severity
    severity_order = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    risks.sort(key=lambda r: severity_order.get(r["severity"], 4))

    return risks


def build_research_json(location_id: str) -> dict:
    """
    Build the consolidated research.json for a single agency.

    This is the master data file consumed by the audit report generator.

    Args:
        location_id: CQC location ID

    Returns:
        Complete research dict
    """
    logger.info("Building research.json for %s", location_id)

    data = load_agency_data(location_id)
    cqc = data.get("cqc", {})
    ch = data.get("companies_house", {})
    website = data.get("website", {})

    overall_rating = cqc.get("ratings", {}).get("overall", "Not yet rated")

    research = {
        "meta": {
            "location_id": location_id,
            "generated_at": datetime.utcnow().isoformat(),
            "pipeline_version": "1.0.0",
            "data_sources": {
                "cqc": bool(cqc),
                "companies_house": ch.get("found", False),
                "website": website.get("website_found", False),
            },
        },
        "agency": {
            "name": cqc.get("name", ""),
            "location_id": location_id,
            "provider_id": cqc.get("provider_id", ""),
            "postal_code": cqc.get("postal_code", ""),
            "region": cqc.get("region", ""),
            "service_type": cqc.get("type", []),
            "specialisms": cqc.get("specialisms", []),
            "registration_status": cqc.get("registration_status", ""),
            "registered_manager": cqc.get("registered_manager", ""),
        },
        "ratings": {
            "overall": overall_rating,
            "tier": classify_rating_tier(overall_rating),
            "domains": cqc.get("ratings", {}).get("domains", {}),
        },
        "domain_findings": extract_domain_findings(cqc),
        "inspection": {
            "dates": cqc.get("inspection_dates", []),
            "report_urls": cqc.get("reports", []),
        },
        "financial": {
            "company_number": ch.get("company_number", ""),
            "company_name": ch.get("company_name", ""),
            "company_status": ch.get("company_status", ""),
            "incorporation_date": ch.get("incorporation_date", ""),
            "accounts_overdue": ch.get("accounts_overdue", False),
            "financials": ch.get("financials", {}),
            "health": ch.get("financial_health", {}),
        },
        "website": {
            "url": website.get("url"),
            "pages_scraped": website.get("pages_scraped", 0),
            "contradictions": website.get("contradictions", []),
        },
        "risk_indicators": extract_risk_indicators(data),
        "risk_summary": {
            "total_risks": 0,
            "critical": 0,
            "high": 0,
            "medium": 0,
            "low": 0,
        },
    }

    # Compute risk summary
    for risk in research["risk_indicators"]:
        research["risk_summary"]["total_risks"] += 1
        severity = risk["severity"]
        if severity in research["risk_summary"]:
            research["risk_summary"][severity] += 1

    # Save
    agency_dir = AGENCIES_DIR / location_id
    agency_dir.mkdir(parents=True, exist_ok=True)

    output_path = agency_dir / "research.json"
    with open(output_path, "w") as f:
        json.dump(research, f, indent=2, default=str)

    logger.info("Saved research.json to %s", output_path)
    return research
