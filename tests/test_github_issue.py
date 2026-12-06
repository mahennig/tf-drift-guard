"""Tests für die Issue-Synchronisierung gegen einen GitHub-Fake (ohne Netzwerk)."""

import unittest
from pathlib import Path

from drift_guard import classify as cls
from drift_guard.github_issue import sync_issue

FIXTURES = Path(__file__).parent / "fixtures"
REPO = "owner/repo"


class FakeGitHub:
    """Speichert Issues im Speicher und beantwortet die genutzten REST-Aufrufe."""

    def __init__(self):
        self.issues: dict[int, dict] = {}
        self.comments: list[tuple[int, str]] = []
        self.calls: list[tuple[str, str]] = []
        self._next = 1

    def request(self, method, path, body=None):
        self.calls.append((method, path))
        prefix = f"/repos/{REPO}/issues"
        if method == "GET" and path.startswith(prefix + "?"):
            items = [i for i in self.issues.values() if "drift" in i["labels"]]
            return [dict(i, labels=[{"name": n} for n in i["labels"]]) for i in items]
        if method == "POST" and path == prefix:
            n = self._next
            self._next += 1
            self.issues[n] = {"number": n, "state": "open", "title": body["title"],
                              "body": body["body"], "labels": list(body["labels"])}
            return {"number": n}
        if method == "POST" and path.endswith("/comments"):
            n = int(path.split("/")[-2])
            self.comments.append((n, body["body"]))
            return {}
        if method == "PATCH" and path.startswith(prefix + "/"):
            n = int(path.rsplit("/", 1)[-1])
            issue = self.issues[n]
            for k, v in body.items():
                if k != "state_reason":
                    issue[k] = v
            return issue
        raise AssertionError(f"unerwarteter Aufruf {method} {path}")


def result(fixture, stack="aws/prod"):
    return cls.classify_plan(cls.load_plan(str(FIXTURES / fixture)), stack)


class SyncIssueTests(unittest.TestCase):
    def setUp(self):
        self.gh = FakeGitHub()

    def test_create_then_update_without_duplicates(self):
        self.assertEqual(sync_issue(self.gh, REPO, result("aws_tags_only.json")), ("created", 1))
        self.assertEqual(self.gh.issues[1]["labels"], ["drift", "drift:low"])

        action, n = sync_issue(self.gh, REPO, result("aws_security_group.json"))
        self.assertEqual((action, n), ("updated", 1))
        self.assertEqual(len(self.gh.issues), 1)
        issue = self.gh.issues[1]
        self.assertEqual(issue["labels"][:2], ["drift", "drift:high"])
        self.assertNotIn("drift:low", issue["labels"])
        self.assertIn("aws_security_group.web", issue["body"])
        self.assertIn("(high)", issue["title"])

    def test_one_issue_per_stack(self):
        sync_issue(self.gh, REPO, result("aws_tags_only.json", "aws/prod"))
        sync_issue(self.gh, REPO, result("azure_mixed.json", "azure/prod"))
        sync_issue(self.gh, REPO, result("aws_tags_only.json", "aws/prod"))
        self.assertEqual(len(self.gh.issues), 2)

    def test_close_when_drift_gone_and_reopen(self):
        sync_issue(self.gh, REPO, result("aws_tags_only.json"))
        self.assertEqual(sync_issue(self.gh, REPO, result("no_drift.json")), ("closed", 1))
        self.assertEqual(self.gh.issues[1]["state"], "closed")
        self.assertEqual(len(self.gh.comments), 1)

        self.assertEqual(sync_issue(self.gh, REPO, result("no_drift.json")), ("noop", 1))
        self.assertEqual(sync_issue(self.gh, REPO, result("deletions.json")), ("reopened", 1))
        self.assertEqual(self.gh.issues[1]["state"], "open")
        self.assertEqual(len(self.gh.issues), 1)

    def test_no_drift_without_issue_is_noop(self):
        self.assertEqual(sync_issue(self.gh, REPO, result("no_drift.json")), ("noop", None))
        self.assertEqual(self.gh.issues, {})

    def test_keeps_foreign_labels(self):
        sync_issue(self.gh, REPO, result("aws_tags_only.json"))
        self.gh.issues[1]["labels"].append("team:network")
        sync_issue(self.gh, REPO, result("azure_mixed.json"))
        self.assertIn("team:network", self.gh.issues[1]["labels"])


if __name__ == "__main__":
    unittest.main()
