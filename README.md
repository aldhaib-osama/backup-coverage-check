# backup-coverage-check

An offline check for resources that no backup plan rule selects.

Backup plans select resources by type and by tags. Coverage breaks in quiet
ways: a volume created without the tag, a table in a service nobody added to the
plan, a rule whose tag key was renamed and now matches nothing. This tool takes
an inventory and a set of plan rules and reports the gap.

Educational prototype by Dahoba. Initial code is AI-assisted. It does not call
AWS, and it has not been run against a real account inventory.

## What it reports

| Check | Severity | Meaning |
| --- | --- | --- |
| `uncovered-resource` | high | No plan rule matches this resource |
| `plan-without-retention` | medium | Plan has no positive `delete_after_days` |
| `plan-without-rules` | medium | Plan has no selection rules at all |
| `rule-matches-nothing` | low | A rule matches no resource, so the tag key or value is probably wrong |

A rule matches when the resource type is in the rule's `resource_types` (or the
rule lists `*`, or lists no types) **and** every entry in `target_tags` is
present on the resource with the same value. Extra tags on the resource do not
stop a match. A rule with no `target_tags` matches every resource of its types,
which is how a whole-service selection behaves.

## Input format

```json
{
  "resources": [
    {"arn": "arn:aws:ec2:eu-west-1:111122223333:volume/vol-0a1b", "type": "EBS", "tags": {"backup": "daily"}}
  ],
  "plans": [
    {"name": "daily-prod",
     "rules": [{"resource_types": ["EBS", "RDS"], "target_tags": {"backup": "daily"}}],
     "lifecycle": {"delete_after_days": 35}}
  ]
}
```

`sample-inventory.json` has five resources and two plans: one covered, one
untagged volume, one table in a service no plan selects, one resource covered by
a plan with no retention, and one rule that matches nothing.

## Usage

```
python3 backup_coverage.py sample-inventory.json
```

Output on the sample file:

```
backup-coverage-check: 5 resource(s), 3 covered (60%), 4 finding(s)
  critical 0 | high 2 | medium 1 | low 1

uncovered:
  arn:aws:ec2:eu-west-1:111122223333:volume/vol-0e4f5a6b  EBS
  arn:aws:dynamodb:eu-west-1:111122223333:table/sessions  DynamoDB
```

Options:

```
--json                 findings as JSON (resources, covered, uncovered, findings, summary)
--fail-on {low,medium,high,critical,never}
                       exit 1 when a finding at or above this severity exists
                       (default: high)
```

Exit codes: `0` clean or below the threshold, `1` findings at or above the
threshold, `2` the input could not be read or parsed.

## How to get the input

The resources list is whatever your inventory can produce: a tag editor export,
an AWS Config query, or the output of a script that lists volumes, databases and
file systems with their tags. The plans list mirrors the selection rules and
lifecycle settings you have configured.

`[TO FILL: how you would produce the inventory list in your environment and how
often you would run the check]`

## Limits

- It compares two lists. If a resource is missing from the inventory, it is not
  in the report, and the tool cannot tell the difference between "covered" and
  "not in the export".
- It reads tag equality only. It does not evaluate IAM conditions, organisation
  policies, cross-account copies, or vault lock.
- It does not check that a recovery point can be restored, only that a rule
  selects the resource.
- It does not know about services whose backups are managed outside the plans
  you list.

## Tests

```
python3 -m unittest -v test_backup_coverage
```

CI runs the tests and the sample check on every push
(`.github/workflows/tests.yml`). `[VERIFY: test count and local run result]`
`[VERIFY: CI run status]`

## Related

- `restore-manifest` lists what a restore needs before you need it.
- `tfstate-secret-scan` looks for credentials left in Terraform state.
- `log-retention-audit` checks how long logs are kept.
