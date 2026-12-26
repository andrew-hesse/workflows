"""Read-only report fixtures. No GitHub access is required."""
import base64
from unittest import TestCase
from unittest.mock import Mock, patch

import pipeline_health as health


START = "2026-01-01T00:00:00Z"
LATER = "2026-01-01T00:01:00Z"
NOW = "2026-01-10T00:00:00Z"
SHA = "a" * 40


class ReportTests(TestCase):
    def test_job_wait_and_runtime_are_distinct(self):
        run = dict(id=1, status="completed", conclusion="success", run_attempt=1,
                   created_at=START, updated_at=LATER)
        job = dict(status="completed", conclusion="success", labels=["linux"],
                   created_at=START, started_at="2026-01-01T00:00:10Z", completed_at=LATER)
        runs = [run, dict(run, id=2, run_attempt=2), dict(run, id=3, conclusion="failure"),
                dict(run, id=4, status="queued", conclusion=None)]
        jobs = {1: [job], 2: [dict(job, conclusion="skipped")], 3: [],
                4: [dict(job, status="queued", conclusion=None, started_at=None, completed_at=None)]}
        result = health.describe_runs(runs, jobs, LATER)
        self.assertEqual(result["first_attempt_wall"], {"samples": 1, "p50_s": 60, "p95_s": 60})
        self.assertEqual(result["job_runtime"]["p50_s"], 50)
        self.assertEqual(result["job_start_wait"]["p95_s"], 10)
        self.assertEqual(result["oldest_queued_s"], 60)
        self.assertEqual(result["requested_runners"], {"linux": 2})
        self.assertEqual(result["green_after_rerun"], 1)
        self.assertEqual(result["failed_runs"], [3])

    def test_wall_time_ends_at_last_job_even_if_run_metadata_changes_later(self):
        run = dict(id=1, status="completed", conclusion="success", run_attempt=1,
                   created_at=START, updated_at=NOW)
        job = dict(status="completed", conclusion="success", started_at=START, completed_at=LATER)
        jobs = {1: [job, dict(job, completed_at="2026-01-01T00:00:23Z")], 2: [job]}
        result = health.describe_runs([run, dict(run, id=2, run_attempt=2)], jobs, NOW)
        self.assertEqual(result["first_attempt_wall"], {"samples": 1, "p50_s": 60, "p95_s": 60})

    def test_empty_and_small_samples(self):
        self.assertIsNone(health.distribution([])["p95_s"])
        self.assertEqual(health.distribution([99, 1, 50]), {"samples": 3, "p50_s": 50, "p95_s": 99})
        self.assertIsNone(health.describe_runs([], {}, NOW)["oldest_queued_s"])

    def test_status_never_silently_passes_missing_checks(self):
        def state(conclusion, legacy=None, count=1):
            checks = {"total_count": count, "check_runs": [{"conclusion": conclusion, "status": "queued"}]}
            statuses = [] if legacy is None else [{"state": legacy}]
            return health.check_state(checks, {"total_count": len(statuses), "statuses": statuses})

        self.assertEqual(state("success"), "passed")
        self.assertEqual(state("success", "failure"), "failed")
        self.assertEqual(state("skipped"), "no passing checks")
        self.assertEqual(state("cancelled"), "cancelled")
        self.assertEqual(state(None), "pending")
        self.assertEqual(state("success", count=2), "incomplete")

    def test_latest_release_preserves_new_failure(self):
        run = dict(id=4, path=".github/workflows/deploy.yml", name="Deploy",
                   head_sha=SHA, conclusion="failure")
        results = health.latest_releases([run, dict(run, id=3, conclusion="success"),
                                          dict(run, name="CI", path="ci.yml")])
        self.assertEqual(results, {"deploy.yml": {"run": 4, "sha": SHA, "state": "failure"}})

    def test_provider_pin_comparison_ignores_comments(self):
        text = ("jobs:\n  lint:\n    uses: org/lib/.github/workflows/lint.yml@v1\n"
                "    # uses: org/lib/.github/workflows/lint.yml@ignored\n"
                f"  ci:\n    uses: 'org/lib/.github/workflows/ci.yml@{SHA}'\n")
        get = Mock(side_effect=[[{"name": "ci.yml"}, {"name": "actions.lock"}],
                                {"encoding": "base64", "content": base64.b64encode(text.encode())}])
        result = health.workflow_inventory(get, SHA, "org/lib@" + SHA)
        self.assertTrue(result["lock_present"])
        self.assertEqual(result["other_refs"], ["v1"])

    def test_renovate_configuration_issue_can_be_open_without_a_pr(self):
        alert = {"number": 12, "title": "Action Required: Fix Renovate Configuration"}
        get = Mock(side_effect=[[dict(alert, pull_request={})] * 100, [alert]])
        self.assertEqual(health.renovate_issues(get), {
            "renovate_config_issues": [12], "renovate_dashboard": None,
        })
        self.assertIn("creator=renovate%5Bbot%5D", get.call_args.args[0])
        self.assertIn("page=2", get.call_args.args[0])

    def test_dashboard_summarizes_problems_without_copying_issue_text(self):
        dashboard = dict(number=3, title="Dependency Dashboard", updated_at=START,
                         body="## Repository Problems\r\nPrivate details\r\n- [x] <!-- manual job -->")
        get = Mock(return_value=[dashboard])
        self.assertEqual(health.renovate_issues(get), {
            "renovate_config_issues": [],
            "renovate_dashboard": {"number": 3, "updated_at": START, "problems": True,
                                    "rerun_requested": True},
        })
        get.assert_called_once()
        dashboard["body"] = "## Detected Dependencies\n- [x] update one dependency\n- [ ] <!-- manual job -->"
        result = health.renovate_issues(get)["renovate_dashboard"]
        self.assertFalse(result["problems"])
        self.assertFalse(result["rerun_requested"])

    def test_renovate_includes_bot_and_branch_but_skips_other_pulls(self):
        pr = dict(number=1, user={"login": "renovate[bot]"}, updated_at=START,
                  head={"ref": "deps", "sha": SHA})
        pulls = [pr, dict(pr, number=2, user={"login": "human"}),
                 dict(pr, number=3, user={"login": "other"}, head={"ref": "renovate/a", "sha": SHA})]
        checks = {"total_count": 0, "check_runs": []}
        legacy = {"total_count": 1, "statuses": [{"state": "success"}]}
        get = Mock(side_effect=[pulls, checks, legacy, checks, legacy])
        rows = health.renovate(get, NOW, 7)
        self.assertEqual([r["number"] for r in rows], [1, 3])
        self.assertTrue(all(r["stale"] and r["state"] == "passed" for r in rows))

    def test_read_only_gh_and_path_validation(self):
        with patch("pipeline_health.subprocess.run") as invoke:
            invoke.return_value.stdout = "{}"
            health.api("repos/org/project")
            self.assertEqual(invoke.call_args.args[0], ["gh", "api", "--method", "GET", "repos/org/project"])
        request = Mock()
        for name in ("../secret", "user/..", "owner/name?ref=other", "owner/repo/actions"):
            with self.assertRaises(ValueError):
                health.report(name, 1, 7, request=request)
        request.assert_not_called()

    def test_missing_jobs_is_an_error(self):
        request = Mock(side_effect=[{"default_branch": "main"}, {"sha": SHA},
                                    {"workflow_runs": [{"id": 4}]}, {"jobs": [], "total_count": 1}])
        with self.assertRaisesRegex(ValueError, "incomplete job list"):
            health.report("org/project", 1, 7, request=request)
