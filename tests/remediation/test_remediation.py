"""Self-healing tests. No cloud access: synthetic `terraform show -json` fixtures."""
from __future__ import annotations

import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

from drift_guard.remediation import accept, hcl, revert
from drift_guard.remediation.__main__ import main
from drift_guard.remediation.config import ConfigError, policy_from_dict
from drift_guard.remediation.decide import decide
from drift_guard.remediation.plan import drifted_resources

FIX = Path(__file__).parent / "fixtures"


def load(rel):
    return json.loads((FIX / rel).read_text())


def low_only_report(drift):
    return {"max_severity": "low", "findings": [{"address": d.address, "severity": "low"} for d in drift]}


class ConfigTest(unittest.TestCase):
    def test_defaults(self):
        p = policy_from_dict({}, "x")
        self.assertEqual((p.mode, p.auto_apply), ("revert", False))

    def test_stack_override(self):
        cfg = {"remediation": {"default_mode": "revert", "stacks": {"dev": {"mode": "accept", "auto_apply": {"enabled": True}}}}}
        self.assertEqual(policy_from_dict(cfg, "dev").mode, "accept")
        self.assertTrue(policy_from_dict(cfg, "dev").auto_apply)
        self.assertFalse(policy_from_dict(cfg, "prod").auto_apply)

    def test_auto_apply_cap_not_configurable(self):
        with self.assertRaises(ConfigError):
            policy_from_dict({"remediation": {"auto_apply": {"enabled": True, "max_severity": "medium"}}}, "x")

    def test_invalid_mode(self):
        with self.assertRaises(ConfigError):
            policy_from_dict({"remediation": {"default_mode": "yolo"}}, "x")


class PlanTest(unittest.TestCase):
    def test_noop_drift_ignored_and_attributes(self):
        drift = drifted_resources(load("azure/drift-plan.json"))
        self.assertEqual([d.address for d in drift], ["azurerm_storage_account.main", 'azurerm_storage_account.logs["a"]'])
        self.assertEqual(drift[0].changed_attributes, ["account_replication_type", "tags"])
        self.assertEqual(drift[0].provider, "azurerm")


class DecideTest(unittest.TestCase):
    def setUp(self):
        self.drift = drifted_resources(load("aws/drift-plan.json"))
        self.report = load("aws/drift-report.json")

    def test_no_drift(self):
        d = decide(policy_from_dict({}, "s"), [], None)
        self.assertEqual((d.action, d.max_severity), ("none", "none"))

    def test_revert_default_opens_pr(self):
        d = decide(policy_from_dict({}, "s"), self.drift, self.report)
        self.assertEqual(d.action, "revert_pr")
        self.assertEqual(d.max_severity, "high")

    def test_auto_apply_requires_opt_in(self):
        d = decide(policy_from_dict({}, "s"), self.drift, low_only_report(self.drift))
        self.assertEqual(d.action, "revert_pr")

    def test_auto_apply_low_with_opt_in(self):
        pol = policy_from_dict({"remediation": {"auto_apply": {"enabled": True}}}, "s")
        d = decide(pol, self.drift, low_only_report(self.drift))
        self.assertEqual(d.action, "auto_apply")

    def test_auto_apply_blocked_by_high(self):
        pol = policy_from_dict({"remediation": {"auto_apply": {"enabled": True}}}, "s")
        d = decide(pol, self.drift, self.report)
        self.assertEqual(d.action, "revert_pr")
        self.assertTrue(any("aws_security_group.web" in r for r in d.reasons))

    def test_missing_severity_is_fail_safe(self):
        pol = policy_from_dict({"remediation": {"auto_apply": {"enabled": True}}}, "s")
        self.assertEqual(decide(pol, self.drift, None).action, "revert_pr")

    def test_report_max_severity_cannot_be_undercut(self):
        pol = policy_from_dict({"remediation": {"auto_apply": {"enabled": True}}}, "s")
        report = low_only_report(self.drift)
        report["max_severity"] = "medium"
        self.assertEqual(decide(pol, self.drift, report).action, "revert_pr")

    def test_auto_apply_blocked_for_delete(self):
        pol = policy_from_dict({"remediation": {"auto_apply": {"enabled": True}}}, "s")
        self.drift[0].actions = ["delete"]
        d = decide(pol, self.drift, low_only_report(self.drift))
        self.assertEqual(d.action, "revert_pr")

    def test_accept_ignores_auto_apply(self):
        pol = policy_from_dict({"remediation": {"default_mode": "accept", "auto_apply": {"enabled": True}}}, "s")
        self.assertEqual(decide(pol, self.drift, low_only_report(self.drift)).action, "accept_pr")

    def test_report_mode(self):
        pol = policy_from_dict({"remediation": {"default_mode": "report"}}, "s")
        self.assertEqual(decide(pol, self.drift, self.report).action, "report")


class HclTest(unittest.TestCase):
    def test_render(self):
        self.assertEqual(hcl.render("a${b}"), '"a$${b}"')
        self.assertEqual(hcl.render({"a": 1, "b-c": True}), '{\n  a     = 1\n  "b-c" = true\n}')
        self.assertEqual(hcl.render(["x", None]), '["x", null]')

    def test_is_literal(self):
        self.assertTrue(hcl.is_literal('"TLS1_2"'))
        self.assertTrue(hcl.is_literal('{\n env = "prod"\n "a b" = 1 }'))
        self.assertTrue(hcl.is_literal('"cost $${x}"'))
        self.assertFalse(hcl.is_literal("var.env"))
        self.assertFalse(hcl.is_literal('"web ${var.env}"'))
        self.assertFalse(hcl.is_literal("merge(local.tags, {a = 1})"))
        self.assertFalse(hcl.is_literal("aws_s3_bucket.logs.id"))

    def test_attributes_skip_nested_blocks_and_comments(self):
        text = (FIX / "aws/main.tf").read_text()
        block = hcl.find_resource_block(text, "aws_security_group", "web")
        attrs = hcl.top_level_attributes(text, block)
        self.assertEqual(set(attrs), {"name", "description", "vpc_id"})
        b2 = hcl.find_resource_block(text, "aws_s3_bucket", "logs")
        a2 = hcl.top_level_attributes(text, b2)
        self.assertEqual(text[a2["bucket"].value_start:a2["bucket"].value_end], '"acme-logs"')

    def test_heredoc_and_braces_in_strings(self):
        text = 'resource "x" "y" {\n  a = "}{"\n  policy = <<EOT\n{ "b": 1 }\nEOT\n  c = 1\n}\n'
        block = hcl.find_resource_block(text, "x", "y")
        self.assertEqual(set(hcl.top_level_attributes(text, block)), {"a", "policy", "c"})


class AcceptTest(unittest.TestCase):
    def _copy(self, name):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        shutil.copy(FIX / name / "main.tf", tmp / "main.tf")
        return tmp

    def test_aws_tags_accepted_sg_manual(self):
        tmp = self._copy("aws")
        res = accept.accept_drift(tmp, drifted_resources(load("aws/drift-plan.json")))
        by = {(r.address, r.attribute): r for r in res}
        self.assertEqual(by[("aws_s3_bucket.logs", "tags")].status, "changed")
        self.assertEqual(by[("aws_security_group.web", "ingress")].status, "manual")
        self.assertNotIn(("aws_s3_bucket.logs", "tags_all"), by)
        text = (tmp / "main.tf").read_text()
        self.assertIn('"cost-center" = "4711"', text)
        self.assertIn('bucket = "acme-logs" # keep name stable', text)
        self.assertIn("cidr_blocks = [\"0.0.0.0/0\"]\n  }\n}", text)  # SG untouched

    def test_azure_scalar_and_map(self):
        tmp = self._copy("azure")
        res = accept.accept_drift(tmp, drifted_resources(load("azure/drift-plan.json")))
        text = (tmp / "main.tf").read_text()
        self.assertIn('account_replication_type = "GRS"', text)
        self.assertIn('owner = "team \\"blue\\""', text)
        logs = [r for r in res if r.address.startswith("azurerm_storage_account.logs")]
        self.assertEqual(logs[0].status, "manual")
        # second, for_each resource keeps LRS
        self.assertEqual(text.count('"LRS"'), 1)

    def test_expression_not_overwritten(self):
        tmp = self._copy("aws")
        drift = drifted_resources(load("aws/drift-plan.json"))
        sg = drift[1]
        sg.before, sg.after = {"description": "web prod"}, {"description": "hacked"}
        sg.changed_attributes = ["description"]
        res = accept.accept_drift(tmp, [sg])
        self.assertEqual(res[0].status, "manual")
        self.assertIn('"web ${var.env}"', (tmp / "main.tf").read_text())

    def test_deleted_and_module_resources_manual(self):
        tmp = self._copy("aws")
        drift = drifted_resources(load("aws/drift-plan.json"))
        drift[0].actions, drift[0].after = ["delete"], None
        drift[1].module_address = "module.net"
        self.assertEqual([r.status for r in accept.accept_drift(tmp, drift)], ["manual", "manual"])


def change(addr, actions):
    return {"address": addr, "change": {"actions": actions}}


class RevertTest(unittest.TestCase):
    now = datetime(2026, 12, 6, 12, tzinfo=timezone.utc)

    def test_verify_ok_and_outside_targets(self):
        plan = {"resource_changes": [change("a.b", ["update"]), change("c.d", ["no-op"])]}
        self.assertTrue(revert.verify(plan, ["a.b"]).ok)
        plan["resource_changes"].append(change("e.f", ["update"]))
        r = revert.verify(plan, ["a.b"])
        self.assertFalse(r.ok)
        self.assertIn("e.f", r.problems[0])

    def test_destroy_needs_reviewed_plan(self):
        plan = {"resource_changes": [change("a.b", ["delete", "create"])]}
        self.assertFalse(revert.verify(plan, ["a.b"]).ok)
        self.assertTrue(revert.verify(plan, ["a.b"], expected_actions={"a.b": ["delete", "create"]}).ok)
        self.assertFalse(revert.verify(plan, ["a.b"], expected_actions={"a.b": ["update"]}).ok)

    def test_auto_apply_only_updates(self):
        self.assertFalse(revert.verify_auto_apply({"resource_changes": [change("a.b", ["create"])]}, ["a.b"]).ok)

    def test_marker_age(self):
        m = revert.build_marker("s", ".", ["a.b"], None, "high", now=self.now - timedelta(hours=100))
        plan = {"resource_changes": [change("a.b", ["update"])]}
        self.assertFalse(revert.verify_marker(plan, m, 72, now=self.now).ok)
        self.assertTrue(revert.verify_marker(plan, m, 200, now=self.now).ok)

    def test_target_args_reject_injection(self):
        self.assertEqual(revert.target_args(['a.b["x"]']), ['-target=a.b["x"]'])
        with self.assertRaises(ValueError):
            revert.target_args(["a.b; rm -rf /"])
        for bad in ["-destroy", "a", "a.b\n-target=c.d", 'a.b["x"] -destroy', 'a.b["x\ny"]', 'a.b["x"', "a.b[x]", ""]:
            with self.subTest(bad), self.assertRaises(ValueError):
                revert.target_args([bad])

    def test_target_args_accept_for_each_keys(self):
        for good in [
            'aws_security_group_rule.in["10.0.0.0/24"]',
            'module.net["eu-central-1"].aws_subnet.a[0]',
            'module.a.module.b.aws_iam_user.u["max@example.com"]',
            'aws_ssm_parameter.p["/app/my key"]',
            r'aws_x.y["with \"quotes\""]',
        ]:
            with self.subTest(good):
                self.assertEqual(revert.target_args([good]), [f"-target={good}"])


class CliTest(unittest.TestCase):
    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        shutil.copytree(FIX / "aws", self.tmp / "infra")
        self.gh_out = self.tmp / "gh_output"
        os.environ["GITHUB_OUTPUT"] = str(self.gh_out)
        self.addCleanup(os.environ.pop, "GITHUB_OUTPUT", None)

    def remediate(self, config):
        cfg = self.tmp / ".drift-guard.json"
        cfg.write_text(json.dumps(config))
        return self.run_cli(
            "remediate", "--plan", str(self.tmp / "infra/drift-plan.json"), "--report", str(self.tmp / "infra/drift-report.json"),
            "--stack", "prod-aws", "--config", str(cfg), "--repo-root", str(self.tmp), "--workdir", "infra",
            "--out-dir", str(self.tmp / "out"),
        )

    def test_revert_flow_end_to_end(self):
        code, _, _ = self.remediate({})
        self.assertEqual(code, 0)
        marker = self.tmp / ".drift-guard/revert/prod-aws.json"
        self.assertTrue(marker.exists())
        self.assertIn("action=revert_pr", self.gh_out.read_text())
        self.assertIn("Merging this PR triggers", (self.tmp / "out/pr-body.md").read_text())
        # after merge: targeted plan only touches reviewed resources
        plan = self.tmp / "apply.json"
        plan.write_text(json.dumps({"resource_changes": [change("aws_s3_bucket.logs", ["update"]), change("aws_security_group.web", ["update"])]}))
        code, out, _ = self.run_cli("verify", "--plan", str(plan), "--marker", str(marker))
        self.assertEqual(code, 0, out)
        code, out, _ = self.run_cli("targets", "--marker", str(marker))
        self.assertEqual(out.split(), ["-target=aws_s3_bucket.logs", "-target=aws_security_group.web"])
        plan.write_text(json.dumps({"resource_changes": [change("aws_iam_role.admin", ["update"])]}))
        code, _, err = self.run_cli("verify", "--plan", str(plan), "--marker", str(marker))
        self.assertEqual(code, 1)
        self.assertIn("aws_iam_role.admin", err)

    def test_missing_report_is_fail_safe(self):
        cfg = self.tmp / ".drift-guard.json"
        cfg.write_text(json.dumps({"remediation": {"auto_apply": {"enabled": True}}}))
        code, out, err = self.run_cli(
            "decide", "--plan", str(self.tmp / "infra/drift-plan.json"), "--report", str(self.tmp / "missing.json"),
            "--stack", "s", "--config", str(cfg), "--out-dir", str(self.tmp / "out"))
        self.assertEqual(code, 0)
        self.assertIn('"action": "revert_pr"', out)
        self.assertIn("not found", err)

    def test_accept_flow_end_to_end(self):
        code, out, _ = self.remediate({"remediation": {"default_mode": "accept"}})
        self.assertEqual(code, 0)
        self.assertIn("cost-center", (self.tmp / "infra/main.tf").read_text())
        body = (self.tmp / "out/pr-body.md").read_text()
        self.assertIn("Needs manual follow-up", body)
        self.assertIn("has-changes=true", self.gh_out.read_text())


if __name__ == "__main__":
    unittest.main()
