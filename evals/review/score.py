"""Summarize a manually scored review evaluation sheet."""

import argparse
import csv
import json
import math
from pathlib import Path
import statistics

from run import SHEET_FIELDS


COUNT_FIELDS = ("defects_total", "caught", "false_claims", "total_claims")
SCORE_FIELDS = COUNT_FIELDS[1:]


def load_sheet(path):
    rows = []
    pairs = set()
    fixtures = {}
    with path.open(encoding="utf-8", newline="") as sheet:
        reader = csv.DictReader(sheet)
        if sorted(reader.fieldnames or []) != sorted(SHEET_FIELDS):
            raise ValueError("expected the columns from the generated review sheet")
        for row in reader:
            fixture, reviewer = row["fixture"], row["reviewer"]
            try:
                if None in row or None in row.values():
                    raise ValueError("expected one value per column")
                fixture, reviewer = row["fixture"].strip(), row["reviewer"].strip()
                pair = (fixture, reviewer)
                if not all(pair) or pair in pairs:
                    raise ValueError("expected a unique, nonempty fixture and reviewer pair")
                pairs.add(pair)
                clean = row["clean"].strip().lower()
                if clean not in ("true", "false"):
                    raise ValueError("clean must be true or false")
                clean = clean == "true"
                defects_total = integer(row, "defects_total")
                if clean != (defects_total == 0):
                    raise ValueError("clean must agree with defects_total")
                fixture_meta = (clean, defects_total)
                if fixtures.setdefault(fixture, fixture_meta) != fixture_meta:
                    raise ValueError("clean and defects_total must agree across reviewers of a fixture")
                exit_code = integer(row, "exit", signed=True)
                timed_out = row["timed_out"].strip().lower()
                if timed_out not in ("true", "false"):
                    raise ValueError("timed_out must be true or false")
                seconds = float(row["seconds"])
                if not math.isfinite(seconds) or seconds < 0:
                    raise ValueError("seconds must be finite and nonnegative")
                scores = None
                if any(row[field].strip() for field in SCORE_FIELDS):
                    caught, false_claims, total_claims = (integer(row, field) for field in SCORE_FIELDS)
                    if clean and (caught != 0 or false_claims != total_claims):
                        raise ValueError("clean fixtures require caught == 0 and false_claims == total_claims")
                    if caught > defects_total:
                        raise ValueError("caught cannot exceed defects_total")
                    # One finding can identify several defects, so caught is
                    # not bounded by the number of claims; but a catch needs
                    # at least one claim that is not false.
                    if false_claims > total_claims:
                        raise ValueError("false_claims cannot exceed total_claims")
                    if caught > 0 and false_claims >= total_claims:
                        raise ValueError("caught needs at least one claim that is not false")
                    scores = dict(zip(SCORE_FIELDS, (caught, false_claims, total_claims)))
            except ValueError as exc:
                raise ValueError(f"line {reader.line_num} ({fixture}/{reviewer}): {exc}") from exc
            rows.append({
                "fixture": fixture, "reviewer": reviewer, "clean": clean,
                "failed": exit_code != 0 or timed_out == "true", "seconds": seconds,
                "defects_total": defects_total, "scores": scores,
            })
    return rows


def integer(row, field, *, signed=False):
    value = row[field].strip()
    digits = value[1:] if signed and value.startswith("-") else value
    if not digits.isascii() or not digits.isdigit():
        qualifier = "" if signed else "nonnegative "
        raise ValueError(f"{field} must be a {qualifier}integer")
    return int(value)


def summarize(rows):
    by_reviewer = {}
    by_fixture = {}
    buggy_fixtures = set()
    not_fully_scored = set()
    failed = {}
    unscored = []
    for row in rows:
        name, fixture = row["reviewer"], row["fixture"]
        by_reviewer.setdefault(name, []).append(row)
        if row["failed"]:
            failed.setdefault(fixture, []).append(name)
            continue
        caught_by = by_fixture.setdefault(fixture, [])
        if not row["clean"]:
            buggy_fixtures.add(fixture)
        if row["scores"] is None:
            unscored.append({"fixture": fixture, "reviewer": name})
            if not row["clean"]:
                not_fully_scored.add(fixture)
        elif row["scores"]["caught"]:
            caught_by.append(name)

    reviewers = {}
    for name, attempts in sorted(by_reviewer.items()):
        successful = [row for row in attempts if not row["failed"]]
        scored = [row | row["scores"] for row in successful if row["scores"] is not None]
        clean = [row for row in scored if row["clean"]]
        buggy = [row for row in scored if not row["clean"]]
        reviewers[name] = {
            "fixtures_reviewed": len(scored),
            "failed_runs": len(attempts) - len(successful),
            "defects_caught": sum(row["caught"] for row in scored),
            "defects_shown": sum(row["defects_total"] for row in scored),
            "buggy_fixtures_caught": sum(row["caught"] > 0 for row in buggy),
            "clean_fixtures_zero_claims": sum(row["total_claims"] == 0 for row in clean),
            "clean_fixtures": len(clean),
            "false_claims_buggy": sum(row["false_claims"] for row in buggy),
            "false_claims_clean": sum(row["false_claims"] for row in clean),
            "total_claims": sum(row["total_claims"] for row in scored),
            "median_seconds": statistics.median(row["seconds"] for row in successful) if successful else None,
        }
    return {
        "reviewers": reviewers,
        "fixtures": {name: sorted(caught_by) for name, caught_by in sorted(by_fixture.items())},
        "uncaught_fixtures": sorted(name for name in buggy_fixtures - not_fully_scored if not by_fixture[name]),
        "not_fully_scored": sorted(not_fully_scored),
        "unscored": unscored,
        **({"failed": {k: sorted(v) for k, v in sorted(failed.items())}} if failed else {}),
    }


def print_summary(summary):
    print(f"Unscored rows: {len(summary['unscored'])}")
    for row in summary["unscored"]:
        print(f"  {row['fixture']}/{row['reviewer']}")
    for name, stats in summary["reviewers"].items():
        print(f"\n{name}")
        print(f"  Fixtures reviewed: {stats['fixtures_reviewed']}")
        print(f"  Failed runs: {stats['failed_runs']}")
        print(f"  Defects caught: {stats['defects_caught']} of {stats['defects_shown']}")
        print(f"  Buggy fixtures with at least one defect caught: {stats['buggy_fixtures_caught']}")
        print(f"  Clean fixtures with zero claims: {stats['clean_fixtures_zero_claims']} of {stats['clean_fixtures']}")
        print(f"  False claims on buggy fixtures: {stats['false_claims_buggy']}")
        print(f"  False claims on clean fixtures: {stats['false_claims_clean']}")
        print(f"  Total claims: {stats['total_claims']}")
        median = stats["median_seconds"]
        print(f"  Median seconds: {format(median, 'g') if median is not None else 'n/a'}")
    print("\nReviewers who caught a defect by fixture")
    for name, reviewers in summary["fixtures"].items():
        print(f"  {name}: {', '.join(reviewers) or 'none'}")
    print("Scored buggy fixtures no reviewer caught: " + (", ".join(summary["uncaught_fixtures"]) or "none"))
    print("Buggy fixtures not fully scored: " + (", ".join(summary["not_fully_scored"]) or "none"))
    if summary.get("failed"):
        print("\nFailed reviewers:")
        for fixture, names in summary["failed"].items():
            print(f"  {fixture} failed: {', '.join(names)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sheet", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        summary = summarize(load_sheet(args.sheet))
    except (OSError, ValueError, csv.Error) as exc:
        parser.exit(1, f"error: {exc}\n")
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print_summary(summary)


if __name__ == "__main__":
    main()
