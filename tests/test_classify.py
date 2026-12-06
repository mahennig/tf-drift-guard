import json
import os
import tempfile
import unittest
from pathlib import Path

from drift_guard import classify as cls
from drift_guard.cli import EXIT_THRESHOLD, main

FIXTURES = Path(__file__).parent / "fixtures"


def load(name: str) -> dict:
    return cls.load_plan(str(FIXTURES / name))


def by_addr(result):
    return {f.address: f for f in result.findings}


class ClassifyTests(unittest.TestCase):
    def test_no_drift(self):
        r = cls.classify_plan(load("no_drift.json"), "s")
        self.assertEqual(r.max_severity, "none")
        self.assertFalse(r.has_drift)
        self.assertFalse(r.to_dict()["drift"])

    def test_tags_only_is_low(self):
        r = cls.classify_plan(load("aws_tags_only.json"), "s")
        self.assertEqual(r.max_severity, "low")
        f = r.findings[0]
        self.assertEqual(f.changed_attributes, ["tags", "tags_all"])
        self.assertEqual(f.provider, "aws")

    def test_security_group_is_high(self):
        r = cls.classify_plan(load("aws_security_group.json"), "s")
        self.assertEqual(r.max_severity, "high")
        self.assertIn("ingress", r.findings[0].changed_attributes)

    def test_refresh_only_drift_source(self):
        r = cls.classify_plan(load("aws_security_group.json"), "s", source="drift")
        self.assertEqual(r.findings[0].severity, "high")
        both = cls.classify_plan(load("aws_security_group.json"), "s", source="both")
        self.assertEqual(len(both.findings), 1)  # pro Adresse nur ein Finding

    def test_azure_mixed(self):
        r = cls.classify_plan(load("azure_mixed.json"), "s")
        f = by_addr(r)
        self.assertEqual(f["azurerm_network_security_rule.ssh"].severity, "high")
        self.assertEqual(f["azurerm_storage_account.data"].severity, "low")
        self.assertEqual(f["azurerm_linux_virtual_machine.app"].severity, "medium")
        self.assertEqual(r.max_severity, "high")
        # Sortierung: high zuerst
        self.assertEqual(r.findings[0].severity, "high")
        self.assertEqual(r.findings[-1].severity, "low")

    def test_deletions_replace_and_missing_are_high(self):
        f = by_addr(cls.classify_plan(load("deletions.json"), "s"))
        self.assertEqual(f["azurerm_resource_group.legacy"].severity, "high")
        self.assertEqual(f["aws_instance.app"].severity, "high")
        self.assertIn("ersetzt", f["aws_instance.app"].reasons[0])
        self.assertEqual(f["aws_sqs_queue.jobs"].severity, "high")

    def test_iam_and_sensitive_attribute(self):
        f = by_addr(cls.classify_plan(load("aws_iam_and_attrs.json"), "s"))
        self.assertEqual(f["aws_iam_role_policy.app"].severity, "high")
        self.assertEqual(f["aws_instance.bastion"].severity, "high")
        self.assertNotIn("data.aws_caller_identity.me", f)  # read wird ignoriert

    def test_tags_plus_other_attr_is_medium(self):
        rc = {
            "address": "aws_s3_bucket.x",
            "type": "aws_s3_bucket",
            "provider_name": "registry.terraform.io/hashicorp/aws",
            "change": {
                "actions": ["update"],
                "before": {"tags": {"a": "1"}, "versioning": False},
                "after": {"tags": {"a": "2"}, "versioning": True},
            },
        }
        self.assertEqual(cls.classify_change(rc).severity, "medium")

    def test_after_unknown_counts_as_changed(self):
        rc = {
            "address": "aws_instance.x",
            "type": "aws_instance",
            "change": {
                "actions": ["update"],
                "before": {"tags": {"a": "1"}, "public_ip": "1.2.3.4"},
                "after": {"tags": {"a": "2"}},
                "after_unknown": {"public_ip": True},
            },
        }
        f = cls.classify_change(rc)
        self.assertIn("public_ip", f.changed_attributes)
        self.assertEqual(f.severity, "medium")

    def test_extra_high_type(self):
        r = cls.classify_plan(
            load("aws_tags_only.json"), "s", extra_high_types=["aws_s3_*"]
        )
        self.assertEqual(r.max_severity, "high")

    def test_rejects_non_plan(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
            json.dump({"foo": 1}, fh)
        try:
            with self.assertRaises(ValueError):
                cls.load_plan(fh.name)
        finally:
            os.unlink(fh.name)


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = os.path.join(self.tmp.name, "report.json")
        self.gh_out = os.path.join(self.tmp.name, "gh_output")
        self.summary = os.path.join(self.tmp.name, "summary.md")
        self._env = {k: os.environ.get(k) for k in ("GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY")}
        os.environ["GITHUB_OUTPUT"] = self.gh_out
        os.environ["GITHUB_STEP_SUMMARY"] = self.summary

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def run_cli(self, *extra):
        return main(["classify", "--plan", str(FIXTURES / "azure_mixed.json"),
                     "--stack", "azure/prod", "--output", self.out, *extra])

    def test_writes_report_and_outputs(self):
        self.assertEqual(self.run_cli(), 0)
        report = json.loads(Path(self.out).read_text())
        self.assertEqual(report["schema_version"], 1)
        self.assertEqual(report["stack"], "azure/prod")
        self.assertTrue(report["drift"])
        self.assertEqual(report["max_severity"], "high")
        self.assertEqual(
            set(report["findings"][0]),
            {"address", "provider", "type", "actions", "severity", "changed_attributes", "reasons"},
        )
        outputs = Path(self.gh_out).read_text()
        self.assertIn("drift-detected=true", outputs)
        self.assertIn("max-severity=high", outputs)
        self.assertIn(f"report-path={self.out}", outputs)
        self.assertIn("drift-guard:stack=azure/prod", Path(self.summary).read_text())

    def test_fail_on(self):
        self.assertEqual(self.run_cli("--fail-on", "high"), EXIT_THRESHOLD)

    def test_missing_file_is_error(self):
        rc = main(["classify", "--plan", "/nope.json", "--stack", "x", "--output", self.out])
        self.assertEqual(rc, 1)


if __name__ == "__main__":
    unittest.main()
