"""Every documented workflow call must match the inputs of the reusable workflow it calls."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

try:
    import yaml
except ImportError:  # the tool itself needs only the standard library
    yaml = None

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github/workflows"
CALL = re.compile(r"^(?:\./|mahennig/tf-drift-guard/)\.github/workflows/([\w-]+\.yml)(?:@\S+)?$")


def workflow_calls():
    for doc in [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))]:
        for block in re.findall(r"```yaml\n(.*?)```", doc.read_text(encoding="utf-8"), re.S):
            data = yaml.safe_load(block)
            if not isinstance(data, dict):
                continue
            for name, job in (data.get("jobs") or {}).items():
                match = CALL.match(job.get("uses", ""))
                if match:
                    yield f"{doc.name}: {name}", match.group(1), job


@unittest.skipIf(yaml is None, "PyYAML not installed")
class DocsExamplesTest(unittest.TestCase):
    def test_inputs_and_permissions(self):
        calls = list(workflow_calls())
        self.assertTrue(calls, "no documented workflow calls found")
        for label, workflow, job in calls:
            with self.subTest(label):
                spec = yaml.safe_load((WORKFLOWS / workflow).read_text(encoding="utf-8"))
                inputs = spec[True]["workflow_call"]["inputs"]  # YAML 1.1 reads the key `on` as True
                given = set(job.get("with", {}))
                required = {k for k, v in inputs.items() if v.get("required")}
                self.assertEqual(given - set(inputs), set(), "unknown inputs")
                self.assertEqual(required - given, set(), "missing required inputs")
                # A called workflow never gets more rights than the calling job grants.
                needed = {k for job_ in spec["jobs"].values() for k in job_.get("permissions", spec["permissions"])}
                self.assertEqual(needed - set(job.get("permissions", {})), set(), "missing permissions")


if __name__ == "__main__":
    unittest.main()
