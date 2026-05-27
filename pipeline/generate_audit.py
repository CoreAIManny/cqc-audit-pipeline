"""
Stage 5: Generate rating-specific audit reports from Jinja2 templates.

Produces HTML audit reports tailored to each agency's CQC rating tier:
- Inadequate: Urgent action plan, breach remediation focus
- Requires Improvement: Targeted improvement roadmap
- Good: Maintenance plan with Outstanding aspiration pathway
- Outstanding: Sustaining excellence framework

Each report includes CORE framework analysis, financial health summary,
website contradiction flags, and actionable recommendations.
"""

import json
import logging
from datetime import datetime
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, TemplateNotFound

from .config import (
    OUTPUT_DIR,
    TEMPLATES_DIR,
    AGENCIES_DIR,
    CONTACT_EMAIL,
    BOOKING_URL,
    COMPANY_NAME,
)

logger = logging.getLogger(__name__)

# Template mapping by rating tier
TEMPLATE_MAP = {
    "inadequate": "audit_inadequate.j2",
    "requires_improvement": "audit_requires_improvement.j2",
    "good": "audit_good.j2",
    "outstanding": "audit_outstanding.j2",
}


def load_research(location_id: str) -> dict:
    """
    Load the research.json for an agency.

    Args:
        location_id: CQC location ID

    Returns:
        Research data dict
    """
    filepath = AGENCIES_DIR / location_id / "research.json"

    if not filepath.exists():
        logger.error("research.json not found for %s", location_id)
        return {}

    with open(filepath) as f:
        return json.load(f)


def select_template(tier: str) -> str:
    """
    Select the appropriate Jinja2 template based on rating tier.

    Args:
        tier: Rating tier from classify_rating_tier()

    Returns:
        Template filename
    """
    template = TEMPLATE_MAP.get(tier)
    if not template:
        logger.warning("Unknown tier '%s' — defaulting to 'good' template", tier)
        template = TEMPLATE_MAP["good"]
    return template


def build_template_context(research: dict) -> dict:
    """
    Build the full context dict passed to the Jinja2 template.

    Enriches research data with computed fields and display helpers.

    Args:
        research: Research data from parse_findings

    Returns:
        Template context dict
    """
    agency = research.get("agency", {})
    ratings = research.get("ratings", {})
    domains = research.get("domain_findings", [])
    financial = research.get("financial", {})
    website = research.get("website", {})
    risks = research.get("risk_indicators", [])
    risk_summary = research.get("risk_summary", {})

    # Compute domain summary stats
    domain_ratings = {d["domain"]: d["rating"] for d in domains}
    domains_below_good = [
        d for d in domains
        if d["rating"] in ["Inadequate", "Requires Improvement", "Requires improvement"]
    ]
    total_breaches = sum(d["breach_count"] for d in domains)

    # Financial display values
    fin_data = financial.get("financials", {})
    health = financial.get("health", {})

    context = {
        # Agency details
        "agency_name": agency.get("name", "Agency"),
        "location_id": agency.get("location_id", ""),
        "postal_code": agency.get("postal_code", ""),
        "region": agency.get("region", ""),
        "service_type": ", ".join(agency.get("service_type", [])),
        "specialisms": agency.get("specialisms", []),
        "registered_manager": agency.get("registered_manager", "Registered Manager"),
        "registration_status": agency.get("registration_status", ""),

        # Ratings
        "overall_rating": ratings.get("overall", "Not yet rated"),
        "rating_tier": ratings.get("tier", "good"),
        "domain_ratings": domain_ratings,
        "domains_below_good": domains_below_good,

        # CORE domain findings
        "domain_findings": domains,
        "total_breaches": total_breaches,

        # Financial
        "company_name": financial.get("company_name", ""),
        "company_number": financial.get("company_number", ""),
        "company_status": financial.get("company_status", ""),
        "accounts_overdue": financial.get("accounts_overdue", False),
        "turnover": _format_currency(fin_data.get("turnover")),
        "net_profit": _format_currency(fin_data.get("net_profit")),
        "net_assets": _format_currency(fin_data.get("net_assets")),
        "financial_health_score": health.get("health_score", "N/A"),
        "financial_risk_flags": health.get("risk_flags", []),
        "financial_summary": health.get("summary", ""),

        # Website
        "website_url": website.get("url", ""),
        "website_found": website.get("website_found", False),
        "contradictions": website.get("contradictions", []),

        # Risks
        "risk_indicators": risks,
        "risk_summary": risk_summary,
        "critical_risks": [r for r in risks if r["severity"] == "critical"],
        "high_risks": [r for r in risks if r["severity"] == "high"],

        # Report metadata
        "generated_date": datetime.utcnow().strftime("%d %B %Y"),
        "generated_timestamp": datetime.utcnow().isoformat(),
        "pipeline_version": research.get("meta", {}).get("pipeline_version", "1.0.0"),

        # Configurable branding
        "contact_email": CONTACT_EMAIL,
        "booking_url": BOOKING_URL,
        "company_name": COMPANY_NAME,
    }

    return context


def _format_currency(value) -> str:
    """Format a numeric value as GBP currency string."""
    if value is None:
        return "Not available"
    try:
        return f"\u00a3{float(value):,.0f}"
    except (ValueError, TypeError):
        return "Not available"


def generate_report(location_id: str) -> Path | None:
    """
    Generate an audit report for a single agency.

    Args:
        location_id: CQC location ID

    Returns:
        Path to generated HTML report, or None on failure
    """
    research = load_research(location_id)
    if not research:
        return None

    tier = research.get("ratings", {}).get("tier", "good")
    template_name = select_template(tier)

    logger.info(
        "Generating %s audit for %s (%s)",
        tier,
        research.get("agency", {}).get("name", location_id),
        location_id,
    )

    # Set up Jinja2
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATES_DIR)),
        autoescape=True,
        trim_blocks=True,
        lstrip_blocks=True,
    )

    try:
        template = env.get_template(template_name)
    except TemplateNotFound:
        logger.error("Template not found: %s", template_name)
        return None

    # Build context and render
    context = build_template_context(research)
    html = template.render(**context)

    # Save report
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    agency_name_slug = research.get("agency", {}).get("name", "agency")
    agency_name_slug = "".join(c if c.isalnum() or c in "-_ " else "" for c in agency_name_slug)
    agency_name_slug = agency_name_slug.strip().replace(" ", "-").lower()

    output_path = OUTPUT_DIR / f"{agency_name_slug}-{tier}-audit.html"

    with open(output_path, "w") as f:
        f.write(html)

    logger.info("Report saved to %s", output_path)
    return output_path


def generate_batch(location_ids: list[str]) -> dict:
    """
    Generate audit reports for multiple agencies.

    Args:
        location_ids: List of CQC location IDs

    Returns:
        Dict with success/failure counts and paths
    """
    results = {
        "total": len(location_ids),
        "success": 0,
        "failed": 0,
        "reports": [],
        "errors": [],
    }

    for location_id in location_ids:
        try:
            path = generate_report(location_id)
            if path:
                results["success"] += 1
                results["reports"].append(str(path))
            else:
                results["failed"] += 1
                results["errors"].append(location_id)
        except Exception as e:
            logger.error("Failed to generate report for %s: %s", location_id, e)
            results["failed"] += 1
            results["errors"].append(location_id)

    logger.info(
        "Batch complete: %d/%d successful",
        results["success"],
        results["total"],
    )
    return results
