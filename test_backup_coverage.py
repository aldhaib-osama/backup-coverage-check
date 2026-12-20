import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout

import backup_coverage as cov


def res(arn, kind, tags=None):
    resource = {"arn": arn, "type": kind}
    if tags is not None:
        resource["tags"] = tags
    return resource


def plan(name, rules, delete_after_days=None):
    entry = {"name": name, "rules": rules}
    if delete_after_days is not None:
        entry["lifecycle"] = {"delete_after_days": delete_after_days}
    return entry


def rule(types=None, tags=None):
    entry = {}
    if types is not None:
        entry["resource_types"] = types
    if tags is not None:
        entry["target_tags"] = tags
    return entry


class Matching(unittest.TestCase):
    def test_tag_and_type_match(self):
        resource = res("arn:vol-1", "EBS", {"backup": "daily"})
        self.assertTrue(cov.rule_matches(rule(["EBS"], {"backup": "daily"}), resource))

    def test_wrong_type_does_not_match(self):
        resource = res("arn:db-1", "RDS", {"backup": "daily"})
        self.assertFalse(cov.rule_matches(rule(["EBS"], {"backup": "daily"}), resource))

    def test_wildcard_type_matches(self):
        resource = res("arn:db-1", "RDS", {"backup": "daily"})
        self.assertTrue(cov.rule_matches(rule(["*"], {"backup": "daily"}), resource))

    def test_no_type_list_matches_any_type(self):
        resource = res("arn:db-1", "RDS", {"backup": "daily"})
        self.assertTrue(cov.rule_matches(rule(None, {"backup": "daily"}), resource))

    def test_missing_tag_does_not_match(self):
        resource = res("arn:vol-1", "EBS", {"env": "prod"})
        self.assertFalse(cov.rule_matches(rule(["EBS"], {"backup": "daily"}), resource))

    def test_extra_tags_are_fine(self):
        resource = res("arn:vol-1", "EBS", {"backup": "daily", "env": "prod"})
        self.assertTrue(cov.rule_matches(rule(["EBS"], {"backup": "daily"}), resource))

    def test_no_tag_requirement_matches_all_of_type(self):
        resource = res("arn:vol-1", "EBS", {})
        self.assertTrue(cov.rule_matches(rule(["EBS"], None), resource))

    def test_string_resource_types_accepted(self):
        resource = res("arn:vol-1", "EBS", {"backup": "daily"})
        self.assertTrue(cov.rule_matches({"resource_types": "EBS", "target_tags": {"backup": "daily"}}, resource))


class Coverage(unittest.TestCase):
    def test_full_coverage_has_no_findings(self):
        resources = [res("arn:vol-1", "EBS", {"backup": "daily"})]
        findings, uncovered = cov.check(resources, [plan("p", [rule(["EBS"], {"backup": "daily"})], 35)])
        self.assertEqual(findings, [])
        self.assertEqual(uncovered, [])

    def test_uncovered_resource_is_high(self):
        resources = [res("arn:vol-1", "EBS", {"backup": "daily"}), res("arn:db-1", "RDS", {})]
        findings, uncovered = cov.check(resources, [plan("p", [rule(["EBS"], {"backup": "daily"})], 35)])
        self.assertEqual([f["check"] for f in findings], ["uncovered-resource"])
        self.assertEqual(findings[0]["severity"], "high")
        self.assertEqual(uncovered[0]["arn"], "arn:db-1")

    def test_untagged_resource_with_type_rule_is_covered(self):
        resources = [res("arn:vol-1", "EBS", {})]
        findings, _ = cov.check(resources, [plan("p", [rule(["EBS"], None)], 35)])
        self.assertEqual(findings, [])

    def test_plan_without_retention(self):
        resources = [res("arn:vol-1", "EBS", {"backup": "daily"})]
        findings, _ = cov.check(resources, [plan("p", [rule(["EBS"], {"backup": "daily"})])])
        self.assertEqual([f["check"] for f in findings], ["plan-without-retention"])

    def test_zero_retention_is_flagged(self):
        resources = [res("arn:vol-1", "EBS", {"backup": "daily"})]
        findings, _ = cov.check(resources, [plan("p", [rule(["EBS"], {"backup": "daily"})], 0)])
        self.assertEqual([f["check"] for f in findings], ["plan-without-retention"])

    def test_rule_matching_nothing_is_low(self):
        resources = [res("arn:vol-1", "EBS", {"backup": "daily"})]
        findings, _ = cov.check(
            resources,
            [plan("p", [rule(["EBS"], {"backup": "weekly"}), rule(["EBS"], {"backup": "daily"})], 35)],
        )
        checks = [f["check"] for f in findings]
        self.assertEqual(checks, ["rule-matches-nothing"])
        self.assertEqual(findings[0]["severity"], "low")

    def test_plan_without_rules(self):
        findings, uncovered = cov.check([res("arn:vol-1", "EBS", {})], [plan("empty", [])])
        checks = sorted(f["check"] for f in findings)
        self.assertEqual(checks, ["plan-without-rules", "uncovered-resource"])
        self.assertEqual(len(uncovered), 1)

    def test_two_plans_cover_different_resources(self):
        resources = [
            res("arn:vol-1", "EBS", {"backup": "daily"}),
            res("arn:db-1", "RDS", {"backup": "weekly"}),
        ]
        plans = [
            plan("daily", [rule(["EBS"], {"backup": "daily"})], 7),
            plan("weekly", [rule(["RDS"], {"backup": "weekly"})], 35),
        ]
        findings, uncovered = cov.check(resources, plans)
        self.assertEqual(findings, [])
        self.assertEqual(uncovered, [])

    def test_uncovered_sorted_after_high_findings(self):
        resources = [res("arn:db-1", "RDS", {})]
        findings, _ = cov.check(resources, [plan("p", [rule(["EBS"], {"backup": "daily"})])])
        self.assertEqual(findings[0]["check"], "uncovered-resource")

    def test_identity_falls_back_to_name(self):
        resources = [{"name": "bucket-a", "type": "S3"}]
        findings, uncovered = cov.check(resources, [])
        self.assertEqual(cov.resource_identity(uncovered[0]), "bucket-a")

    def test_summary_counts(self):
        resources = [res("arn:db-1", "RDS", {})]
        findings, _ = cov.check(resources, [plan("p", [rule(["EBS"], {"backup": "daily"})])])
        self.assertEqual(cov.summarize(findings)["high"], 1)


class Loading(unittest.TestCase):
    def write(self, payload):
        handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        handle.write(json.dumps(payload))
        handle.close()
        self.addCleanup(os.unlink, handle.name)
        return handle.name

    def test_loads_both_lists(self):
        path = self.write({"resources": [], "plans": []})
        resources, plans = cov.load_input(path)
        self.assertEqual((resources, plans), ([], []))

    def test_missing_plans_raises(self):
        path = self.write({"resources": []})
        with self.assertRaises(ValueError):
            cov.load_input(path)

    def test_non_object_raises(self):
        path = self.write([1, 2, 3])
        with self.assertRaises(ValueError):
            cov.load_input(path)


class CommandLine(unittest.TestCase):
    def setUp(self):
        payload = {
            "resources": [res("arn:vol-1", "EBS", {"backup": "daily"}), res("arn:db-1", "RDS", {})],
            "plans": [plan("p", [rule(["EBS"], {"backup": "daily"})], 35)],
        }
        handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        handle.write(json.dumps(payload))
        handle.close()
        self.path = handle.name
        self.addCleanup(os.unlink, self.path)

    def test_exit_one_on_uncovered(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(cov.main([self.path]), 1)

    def test_fail_on_never(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(cov.main([self.path, "--fail-on", "never"]), 0)

    def test_json_output(self):
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            cov.main([self.path, "--json", "--fail-on", "never"])
        payload = json.loads(buffer.getvalue())
        self.assertEqual(payload["resources"], 2)
        self.assertEqual(payload["covered"], 1)
        self.assertEqual(payload["uncovered"], ["arn:db-1"])

    def test_missing_file_exits_two(self):
        self.assertEqual(cov.main(["/nonexistent/inventory.json"]), 2)


if __name__ == "__main__":
    unittest.main()
