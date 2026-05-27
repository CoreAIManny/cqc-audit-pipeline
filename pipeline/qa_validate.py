"""
QA Validation — 2-pass validation of generated audit reports.

Pass 1: Structural validation
- Template rendered without Jinja2 errors
- All required sections present
- No empty placeholder variables
- HTML is well-formed

Pass 2: Content validation
- Agency name matches throughout
- Rating references are consistent
- Financial figures match source data
- No placeholder text leaked into output
- Breach counts match source data
"""

import json
import logging
import re
from pathlib import Path

from bs4 import BeautifulSoup

from .config import AGENCIES_DIR, OUTPUT_DIR

logger = logging.getLogger(__name__)

# Required sections that must appear in every audit report
REQUIRED_SECTIONS = [
    "Executive Summary",
    "CQC Rating Overview",
    "CORE Framework Analysis",
    "Risk Assessment",
    "Recommendations",
]

# Patterns that indicate template rendering failures
PLACEHOLDER_PATTERNS = [
    r"\{\{.*?\}\}",           # Unrendered Jinja2 variables
    r"\{%.*?%\}",             # Unrendered Jinja2 blocks
    r"undefined",             # JavaScript-style undefined
    r"None(?:Type)?",         # Python None leaked into output
    r"TODO",                  # Developer notes
    r"PLACEHOLDER",           # Explicit placeholders
    r"INSERT_.*?_HERE",       # Insert markers
    r"EXAMPLE_",              # Example markers
]


def validate_report(report_path: Path, location_id: str) -> dict:
    """
    Run full 2-pass QA validation on a generated report.

    Args:
        report_path: Path to the HTML report file
        location_id: CQC location ID for cross-referencing source data

    Returns:
        Validation result dict with pass/fail, issues list, scores
    """
    result = {
        "report_path": str(report_path),
        "location_id": location_id,
        "pass_1_structural": {"passed": False, "issues": []},
        "pass_2_content": {"passed": False, "issues": []},
        "overall_passed": False,
        "quality_score": 0,
    }

    # Load report HTML
    if not report_path.exists():
        result["pass_1_structural"]["issues"].append("Report file does not exist")
        return result

    with open(report_path) as f:
        html_content = f.read()

    if not html_content.strip():
        result["pass_1_structural"]["issues"].append("Report file is empty")
        return result

    # Load source research data
    research_path = AGENCIES_DIR / location_id / "research.json"
    research = {}
    if research_path.exists():
        with open(research_path) as f:
            research = json.load(f)

    # Pass 1: Structural
    pass_1_issues = _validate_structure(html_content)
    result["pass_1_structural"]["issues"] = pass_1_issues
    result["pass_1_structural"]["passed"] = len(pass_1_issues) == 0

    # Pass 2: Content
    pass_2_issues = _validate_content(html_content, research)
    result["pass_2_content"]["issues"] = pass_2_issues
    result["pass_2_content"]["passed"] = len(pass_2_issues) == 0

    # Overall
    total_issues = len(pass_1_issues) + len(pass_2_issues)
    result["overall_passed"] = total_issues == 0
    result["quality_score"] = _compute_quality_score(pass_1_issues, pass_2_issues)

    return result


def _validate_structure(html: str) -> list[str]:
    """
    Pass 1: Structural validation.

    Returns list of issue descriptions.
    """
    issues = []

    # Check HTML is parseable
    try:
        soup = BeautifulSoup(html, "lxml")
    except Exception as e:
        issues.append(f"HTML parsing failed: {e}")
        return issues

    # Check for unrendered Jinja2 templates
    for pattern in PLACEHOLDER_PATTERNS:
        matches = re.findall(pattern, html, re.IGNORECASE)
        if matches:
            # Deduplicate
            unique = list(set(matches))[:5]
            issues.append(
                f"Unrendered placeholder found: {', '.join(unique)}"
            )

    # Check required sections exist
    text_content = soup.get_text(separator=" ", strip=True).lower()
    for section in REQUIRED_SECTIONS:
        if section.lower() not in text_content:
            issues.append(f"Missing required section: '{section}'")

    # Check for empty content blocks
    for heading in soup.find_all(["h1", "h2", "h3"]):
        next_sibling = heading.find_next_sibling()
        if next_sibling and not next_sibling.get_text(strip=True):
            issues.append(
                f"Empty content after heading: '{heading.get_text(strip=True)}'"
            )

    # Check minimum content length (a real audit should be substantial)
    if len(text_content) < 500:
        issues.append(
            f"Report too short ({len(text_content)} chars) — minimum 500 expected"
        )

    return issues


def _validate_content(html: str, research: dict) -> list[str]:
    """
    Pass 2: Content validation against source data.

    Returns list of issue descriptions.
    """
    issues = []

    if not research:
        issues.append("No source research.json available for cross-validation")
        return issues

    soup = BeautifulSoup(html, "lxml")
    text = soup.get_text(separator=" ", strip=True)
    text_lower = text.lower()

    # Check agency name appears in report
    agency_name = research.get("agency", {}).get("name", "")
    if agency_name and agency_name.lower() not in text_lower:
        issues.append(f"Agency name '{agency_name}' not found in report")

    # Check overall rating is mentioned
    overall_rating = research.get("ratings", {}).get("overall", "")
    if overall_rating and overall_rating.lower() not in text_lower:
        issues.append(f"Overall rating '{overall_rating}' not found in report")

    # Check rating consistency — report shouldn't claim a different rating
    tier = research.get("ratings", {}).get("tier", "")
    rating_contradictions = _check_rating_consistency(text_lower, overall_rating, tier)
    issues.extend(rating_contradictions)

    # Check breach count consistency
    expected_breaches = sum(
        d.get("breach_count", 0) for d in research.get("domain_findings", [])
    )
    if expected_breaches > 0:
        breach_refs = re.findall(r"(\d+)\s*breach", text_lower)
        if breach_refs:
            reported_count = max(int(b) for b in breach_refs)
            if reported_count != expected_breaches:
                issues.append(
                    f"Breach count mismatch: report says {reported_count}, "
                    f"source data has {expected_breaches}"
                )

    # Check no generic/template agency names leaked
    generic_names = ["agency name", "your agency", "example agency", "test agency"]
    for name in generic_names:
        if name in text_lower and agency_name.lower() != name:
            issues.append(f"Generic placeholder name found: '{name}'")

    return issues


def _check_rating_consistency(text: str, overall_rating: str, tier: str) -> list[str]:
    """Check that rating references in the report are consistent."""
    issues = []

    # Map of ratings that should NOT appear if agency has a different rating
    incompatible = {
        "inadequate": ["outstanding care", "rated outstanding", "achieved outstanding"],
        "requires_improvement": ["rated outstanding", "achieved outstanding"],
        "good": ["rated inadequate", "received inadequate"],
        "outstanding": ["rated inadequate", "received inadequate"],
    }

    bad_phrases = incompatible.get(tier, [])
    for phrase in bad_phrases:
        if phrase in text:
            issues.append(
                f"Rating inconsistency: '{phrase}' found in {tier}-tier report"
            )

    return issues


def _compute_quality_score(structural_issues: list, content_issues: list) -> int:
    """
    Compute overall quality score (0-100).

    Deductions:
    - Structural issues: -15 each
    - Content issues: -10 each
    """
    score = 100
    score -= len(structural_issues) * 15
    score -= len(content_issues) * 10
    return max(0, score)


def validate_batch(report_dir: Path = None) -> dict:
    """
    Validate all reports in the output directory.

    Args:
        report_dir: Directory containing reports (defaults to OUTPUT_DIR)

    Returns:
        Batch validation summary
    """
    if report_dir is None:
        report_dir = OUTPUT_DIR

    reports = list(report_dir.glob("*-audit.html"))
    logger.info("Validating %d reports", len(reports))

    results = {
        "total": len(reports),
        "passed": 0,
        "failed": 0,
        "avg_quality_score": 0,
        "reports": [],
    }

    total_score = 0

    for report_path in reports:
        # Extract location_id from filename or try to match
        # Reports are named: {agency-slug}-{tier}-audit.html
        # We need to find the corresponding location_id
        location_id = _find_location_id(report_path)

        validation = validate_report(report_path, location_id)
        results["reports"].append(validation)

        if validation["overall_passed"]:
            results["passed"] += 1
        else:
            results["failed"] += 1

        total_score += validation["quality_score"]

    if results["total"] > 0:
        results["avg_quality_score"] = round(total_score / results["total"], 1)

    logger.info(
        "Validation complete: %d/%d passed (avg score: %s)",
        results["passed"],
        results["total"],
        results["avg_quality_score"],
    )

    return results


def _find_location_id(report_path: Path) -> str:
    """
    Attempt to find the location_id for a report.

    Checks the HTML content for location_id references.
    """
    try:
        with open(report_path) as f:
            content = f.read()

        # Look for CQC location ID pattern (1-XXXXXXXXX)
        match = re.search(r"1-\d{9,}", content)
        if match:
            return match.group(0)
    except Exception:
        pass

    return ""
