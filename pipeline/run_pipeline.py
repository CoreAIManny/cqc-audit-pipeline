"""
Pipeline orchestrator — runs all 5 stages end-to-end.

Supports:
- Single agency processing
- Batch processing with resume on failure
- Stage-by-stage execution
- Progress tracking and logging
"""

import argparse
import json
import logging
import sys
import time
from datetime import datetime
from pathlib import Path

from .config import (
    AGENCIES_DIR,
    DATA_DIR,
    OUTPUT_DIR,
    BATCH_SIZE,
    REQUEST_DELAY,
    RESUME_ON_FAILURE,
)
from .scrape_cqc import scrape_agency, fetch_provider_list
from .scrape_ch import scrape_company
from .scrape_website import scrape_agency_website
from .parse_findings import build_research_json
from .generate_audit import generate_report
from .qa_validate import validate_report

logger = logging.getLogger(__name__)


def setup_logging(verbose: bool = False):
    """Configure logging for the pipeline."""
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def run_single(location_id: str, skip_stages: list[str] = None) -> dict:
    """
    Run the full pipeline for a single agency.

    Args:
        location_id: CQC location ID
        skip_stages: List of stage names to skip (e.g., ['website', 'financial'])

    Returns:
        Pipeline result dict
    """
    skip = set(skip_stages or [])
    result = {
        "location_id": location_id,
        "started_at": datetime.utcnow().isoformat(),
        "stages": {},
        "success": False,
    }

    # Stage 1: CQC Scrape
    if "cqc" not in skip:
        logger.info("── Stage 1: Scraping CQC for %s", location_id)
        try:
            cqc_data = scrape_agency(location_id)
            result["stages"]["cqc"] = {"status": "success", "records": 1}
        except Exception as e:
            logger.error("Stage 1 failed: %s", e)
            result["stages"]["cqc"] = {"status": "failed", "error": str(e)}
            if not RESUME_ON_FAILURE:
                return result
            cqc_data = {}
    else:
        # Load existing
        cqc_path = AGENCIES_DIR / location_id / "cqc.json"
        cqc_data = {}
        if cqc_path.exists():
            with open(cqc_path) as f:
                cqc_data = json.load(f)

    time.sleep(REQUEST_DELAY)

    # Stage 2: Companies House
    if "financial" not in skip:
        logger.info("── Stage 2: Scraping Companies House for %s", location_id)
        try:
            agency_name = cqc_data.get("name", "")
            if agency_name:
                scrape_company(agency_name, location_id)
                result["stages"]["companies_house"] = {"status": "success"}
            else:
                result["stages"]["companies_house"] = {"status": "skipped", "reason": "no agency name"}
        except Exception as e:
            logger.error("Stage 2 failed: %s", e)
            result["stages"]["companies_house"] = {"status": "failed", "error": str(e)}
    else:
        result["stages"]["companies_house"] = {"status": "skipped"}

    time.sleep(REQUEST_DELAY)

    # Stage 3: Website Scrape
    if "website" not in skip:
        logger.info("── Stage 3: Scraping agency website for %s", location_id)
        try:
            scrape_agency_website(
                agency_name=cqc_data.get("name", ""),
                postal_code=cqc_data.get("postal_code", ""),
                cqc_data=cqc_data,
                location_id=location_id,
            )
            result["stages"]["website"] = {"status": "success"}
        except Exception as e:
            logger.error("Stage 3 failed: %s", e)
            result["stages"]["website"] = {"status": "failed", "error": str(e)}
    else:
        result["stages"]["website"] = {"status": "skipped"}

    # Stage 4: Parse Findings
    logger.info("── Stage 4: Parsing findings for %s", location_id)
    try:
        build_research_json(location_id)
        result["stages"]["parse"] = {"status": "success"}
    except Exception as e:
        logger.error("Stage 4 failed: %s", e)
        result["stages"]["parse"] = {"status": "failed", "error": str(e)}
        if not RESUME_ON_FAILURE:
            return result

    # Stage 5: Generate Audit Report
    logger.info("── Stage 5: Generating audit report for %s", location_id)
    try:
        report_path = generate_report(location_id)
        if report_path:
            result["stages"]["generate"] = {"status": "success", "output": str(report_path)}

            # QA Validation
            logger.info("── QA: Validating report for %s", location_id)
            qa_result = validate_report(report_path, location_id)
            result["stages"]["qa"] = {
                "status": "passed" if qa_result["overall_passed"] else "issues_found",
                "quality_score": qa_result["quality_score"],
                "issues": (
                    qa_result["pass_1_structural"]["issues"]
                    + qa_result["pass_2_content"]["issues"]
                ),
            }
        else:
            result["stages"]["generate"] = {"status": "failed", "error": "No report generated"}
    except Exception as e:
        logger.error("Stage 5 failed: %s", e)
        result["stages"]["generate"] = {"status": "failed", "error": str(e)}

    result["completed_at"] = datetime.utcnow().isoformat()
    result["success"] = all(
        s.get("status") in ("success", "skipped", "passed", "issues_found")
        for s in result["stages"].values()
    )

    return result


def run_batch(
    service_type: str = "Homecare agencies",
    region: str = None,
    limit: int = None,
    skip_stages: list[str] = None,
) -> dict:
    """
    Run the pipeline for a batch of agencies.

    Fetches provider list from CQC API and processes each agency.
    Supports resume: checks for existing research.json before re-processing.

    Args:
        service_type: CQC service type to filter
        region: Optional region filter
        limit: Max agencies to process (None = all)
        skip_stages: Stages to skip

    Returns:
        Batch result summary
    """
    logger.info("Starting batch run — %s, region=%s, limit=%s", service_type, region, limit)

    # Fetch provider list
    providers = fetch_provider_list(service_type=service_type, region=region)

    if limit:
        providers = providers[:limit]

    logger.info("Processing %d agencies", len(providers))

    # Track progress
    progress_file = DATA_DIR / "batch_progress.json"
    processed = set()

    if progress_file.exists():
        with open(progress_file) as f:
            progress_data = json.load(f)
            processed = set(progress_data.get("processed", []))
        logger.info("Resuming — %d already processed", len(processed))

    batch_result = {
        "started_at": datetime.utcnow().isoformat(),
        "total": len(providers),
        "success": 0,
        "failed": 0,
        "skipped": 0,
        "results": [],
    }

    for i, provider in enumerate(providers):
        location_id = provider.get("locationId", "")

        if not location_id:
            continue

        if location_id in processed:
            batch_result["skipped"] += 1
            logger.info("[%d/%d] Skipping %s (already processed)", i + 1, len(providers), location_id)
            continue

        logger.info(
            "[%d/%d] Processing %s — %s",
            i + 1,
            len(providers),
            location_id,
            provider.get("name", "Unknown"),
        )

        try:
            result = run_single(location_id, skip_stages=skip_stages)
            batch_result["results"].append(result)

            if result["success"]:
                batch_result["success"] += 1
            else:
                batch_result["failed"] += 1

            # Update progress
            processed.add(location_id)
            with open(progress_file, "w") as f:
                json.dump({"processed": list(processed)}, f)

        except Exception as e:
            logger.error("Fatal error processing %s: %s", location_id, e)
            batch_result["failed"] += 1

        # Rate limiting
        time.sleep(REQUEST_DELAY)

    batch_result["completed_at"] = datetime.utcnow().isoformat()

    # Save batch summary
    summary_path = OUTPUT_DIR / "batch_summary.json"
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    with open(summary_path, "w") as f:
        json.dump(batch_result, f, indent=2, default=str)

    logger.info(
        "Batch complete: %d success, %d failed, %d skipped out of %d",
        batch_result["success"],
        batch_result["failed"],
        batch_result["skipped"],
        batch_result["total"],
    )

    return batch_result


def main():
    """CLI entry point."""
    parser = argparse.ArgumentParser(
        description="CQC Audit Pipeline — automated compliance audits for UK care agencies"
    )
    subparsers = parser.add_subparsers(dest="command", help="Pipeline commands")

    # Single agency
    single_parser = subparsers.add_parser("single", help="Process a single agency")
    single_parser.add_argument("location_id", help="CQC location ID (e.g., 1-123456789)")
    single_parser.add_argument(
        "--skip", nargs="*", default=[],
        choices=["cqc", "financial", "website"],
        help="Stages to skip"
    )

    # Batch
    batch_parser = subparsers.add_parser("batch", help="Process agencies in batch")
    batch_parser.add_argument(
        "--service-type", default="Homecare agencies",
        help="CQC service type (default: 'Homecare agencies')"
    )
    batch_parser.add_argument("--region", help="Region filter")
    batch_parser.add_argument("--limit", type=int, help="Max agencies to process")
    batch_parser.add_argument(
        "--skip", nargs="*", default=[],
        choices=["cqc", "financial", "website"],
        help="Stages to skip"
    )

    # Common args
    parser.add_argument("-v", "--verbose", action="store_true", help="Verbose logging")

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(1)

    setup_logging(verbose=args.verbose)

    if args.command == "single":
        result = run_single(args.location_id, skip_stages=args.skip)
        print(json.dumps(result, indent=2))
        sys.exit(0 if result["success"] else 1)

    elif args.command == "batch":
        result = run_batch(
            service_type=args.service_type,
            region=args.region,
            limit=args.limit,
            skip_stages=args.skip,
        )
        print(f"\nBatch complete: {result['success']}/{result['total']} successful")
        sys.exit(0 if result["failed"] == 0 else 1)


if __name__ == "__main__":
    main()
