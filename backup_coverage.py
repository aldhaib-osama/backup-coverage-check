#!/usr/bin/env python3
"""Check which resources are covered by a set of backup plan rules, offline.

Input is a JSON file with two lists: the resources you have, and the backup
plans you think cover them. Each plan rule selects resources by type and by
tags, the way AWS Backup selection does. The tool reports resources that no rule
matches, plans with no retention, and rules that match nothing.

Standard library only. Educational prototype, not a replacement for the
provider's own coverage reporting.
"""

import argparse
import json
import sys

SEVERITY_ORDER = {"low": 0, "medium": 1, "high": 2, "critical": 3}


def load_input(path):
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError("input must be a JSON object")
    resources = data.get("resources")
    plans = data.get("plans")
    if not isinstance(resources, list) or not isinstance(plans, list):
        raise ValueError("input needs 'resources' and 'plans' lists")
    return resources, plans


def resource_type(resource):
    return str(resource.get("type", "")).strip()


def resource_tags(resource):
    tags = resource.get("tags") or {}
    if not isinstance(tags, dict):
        return {}
    return {str(k): str(v) for k, v in tags.items()}


def rule_types(rule):
    types = rule.get("resource_types") or []
    if isinstance(types, str):
        types = [types]
    return [str(t).strip() for t in types]


def rule_tags(rule):
    tags = rule.get("target_tags") or {}
    if not isinstance(tags, dict):
        return {}
    return {str(k): str(v) for k, v in tags.items()}


def rule_matches(rule, resource):
    types = rule_types(rule)
    if types and "*" not in types and resource_type(resource) not in types:
        return False
    wanted = rule_tags(rule)
    have = resource_tags(resource)
    for key, value in wanted.items():
        if have.get(key) != value:
            return False
    return True


def check(resources, plans):
    findings = []
    matches = {}
    for plan_index, plan in enumerate(plans):
        name = plan.get("name") or "plan-%d" % (plan_index + 1)
        rules = plan.get("rules") or []
        if not isinstance(rules, list) or not rules:
            findings.append(
                {
                    "check": "plan-without-rules",
                    "severity": "medium",
                    "plan": name,
                    "detail": "plan has no selection rules, so it backs up nothing",
                }
            )
            continue
        for rule_index, rule in enumerate(rules):
            if not isinstance(rule, dict):
                continue
            matched = [r for r in resources if rule_matches(rule, r)]
            matches[(plan_index, rule_index)] = matched
            for resource in matched:
                matches.setdefault("covered", set()).add(resource_identity(resource))
            if not matched:
                findings.append(
                    {
                        "check": "rule-matches-nothing",
                        "severity": "low",
                        "plan": name,
                        "detail": "rule %d (types %s, tags %s) matched no resource; check the tag keys"
                        % (
                            rule_index + 1,
                            ", ".join(rule_types(rule)) or "any",
                            describe_tags(rule_tags(rule)),
                        ),
                    }
                )
        lifecycle = plan.get("lifecycle") or {}
        days = lifecycle.get("delete_after_days")
        if not isinstance(days, int) or days <= 0:
            findings.append(
                {
                    "check": "plan-without-retention",
                    "severity": "medium",
                    "plan": name,
                    "detail": "plan has no positive delete_after_days, so recovery points are kept indefinitely",
                }
            )

    covered = matches.get("covered", set())
    uncovered = [r for r in resources if resource_identity(r) not in covered]
    for resource in uncovered:
        findings.append(
            {
                "check": "uncovered-resource",
                "severity": "high",
                "resource": resource_identity(resource),
                "detail": "no plan rule matches this %s resource" % (resource_type(resource) or "unknown"),
            }
        )

    findings.sort(
        key=lambda f: (
            -SEVERITY_ORDER[f["severity"]],
            f.get("resource") or f.get("plan") or "",
            f["check"],
        )
    )
    return findings, uncovered


def resource_identity(resource):
    return str(resource.get("arn") or resource.get("id") or resource.get("name") or "(unnamed)")


def describe_tags(tags):
    if not tags:
        return "none"
    return ", ".join("%s=%s" % (k, v) for k, v in sorted(tags.items()))


def summarize(findings):
    counts = {name: 0 for name in ("critical", "high", "medium", "low")}
    for finding in findings:
        counts[finding["severity"]] += 1
    return counts


def render_text(resources, findings, uncovered):
    counts = summarize(findings)
    total = len(resources)
    covered = total - len(uncovered)
    percent = (100.0 * covered / total) if total else 100.0
    lines = [
        "backup-coverage-check: %d resource(s), %d covered (%.0f%%), %d finding(s)"
        % (total, covered, percent, len(findings))
    ]
    lines.append(
        "  critical %d | high %d | medium %d | low %d"
        % (counts["critical"], counts["high"], counts["medium"], counts["low"])
    )
    if uncovered:
        lines.append("")
        lines.append("uncovered:")
        for resource in uncovered:
            lines.append(
                "  %-55s %s" % (resource_identity(resource), resource_type(resource) or "unknown")
            )
    others = [f for f in findings if f["check"] != "uncovered-resource"]
    if others:
        lines.append("")
        for finding in others:
            lines.append(
                "%-8s %-22s %s" % (finding["severity"].upper(), finding["check"], finding.get("plan") or "")
            )
            lines.append("         %s" % finding["detail"])
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Report resources that no backup plan rule selects."
    )
    parser.add_argument("path", help="JSON file with resources and plans")
    parser.add_argument("--json", action="store_true", help="print findings as JSON")
    parser.add_argument(
        "--fail-on",
        default="high",
        choices=["low", "medium", "high", "critical", "never"],
        help="exit 1 when a finding at or above this severity exists (default: high)",
    )
    args = parser.parse_args(argv)

    try:
        resources, plans = load_input(args.path)
    except (OSError, ValueError) as error:
        print("error: %s" % error, file=sys.stderr)
        return 2

    findings, uncovered = check(resources, plans)
    if args.json:
        print(
            json.dumps(
                {
                    "resources": len(resources),
                    "covered": len(resources) - len(uncovered),
                    "uncovered": [resource_identity(r) for r in uncovered],
                    "findings": findings,
                    "summary": summarize(findings),
                },
                indent=2,
            )
        )
    else:
        print(render_text(resources, findings, uncovered))

    if args.fail_on == "never":
        return 0
    threshold = SEVERITY_ORDER[args.fail_on]
    if any(SEVERITY_ORDER[f["severity"]] >= threshold for f in findings):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
