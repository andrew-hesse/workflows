"""Read a bounded sample of GitHub Actions and Renovate activity using gh."""
import argparse
import base64
from collections import Counter
from datetime import datetime, timezone
from itertools import chain
import json
import math
import re
import subprocess
import sys
from urllib.parse import quote


REPO = r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+"
SHA = r"[a-f0-9]{40}"
FAILED = {"failure", "error", "timed_out", "action_required", "startup_failure", "stale"}
RELEASE = re.compile(r"(?:deploy|publish|release|docker|container|^build$)", re.I)


def api(path):
    response = subprocess.run(
        ["gh", "api", "--method", "GET", path],
        capture_output=True, text=True, timeout=45, check=True,
    )
    return json.loads(response.stdout)


def moment(timestamp):
    return datetime.fromisoformat(timestamp.replace("Z", "+00:00"))


def seconds(start, end):
    return max(0, round((moment(end) - moment(start)).total_seconds()))


def distribution(values):
    ordered = sorted(values)
    result = {"samples": len(ordered)}
    for percentile in (50, 95):
        index = math.ceil(len(ordered) * percentile / 100) - 1
        result[f"p{percentile}_s"] = ordered[index] if ordered else None
    return result


def describe_runs(runs, jobs_by_run, now):
    results, pools, wait, duration = Counter(), Counter(), [], []
    for run in runs:
        results[run["conclusion"] or run["status"]] += 1
        if run["status"] == "completed" and run["run_attempt"] == 1:
            # updated_at can change months after the run actually finished.
            ends = [job["completed_at"] for job in jobs_by_run[run["id"]]
                    if job["conclusion"] != "skipped" and job.get("completed_at")]
            if ends:
                duration.append(seconds(run["created_at"], max(ends)))
    queued, runtime = [], []
    for job in chain.from_iterable(jobs_by_run.values()):
        if job["conclusion"] == "skipped":
            continue
        # Count jobs by requested label, never by a self-hosted machine name.
        pool = ",".join(sorted(job.get("labels") or [])) or "unknown"
        pools[pool] += 1
        if job.get("created_at"):
            if job["status"] == "queued":
                queued.append(seconds(job["created_at"], now))
            elif job.get("started_at"):
                wait.append(seconds(job["created_at"], job["started_at"]))
        if job.get("started_at") and job.get("completed_at"):
            runtime.append(seconds(job["started_at"], job["completed_at"]))
    return {
        "runs": len(runs),
        "outcomes": dict(results),
        "failed_runs": [r["id"] for r in runs if r["conclusion"] in FAILED],
        "rerun": sum(r["run_attempt"] > 1 for r in runs),
        "green_after_rerun": sum(r["run_attempt"] > 1 and r["conclusion"] == "success" for r in runs),
        "first_attempt_wall": distribution(duration),
        "job_start_wait": distribution(wait),
        "job_runtime": distribution(runtime),
        "queued_jobs": len(queued),
        "oldest_queued_s": max(queued, default=None),
        "requested_runners": dict(pools),
    }


def check_state(checks, statuses):
    states = [item["conclusion"] or item["status"] for item in checks["check_runs"]]
    states.extend(item["state"] for item in statuses["statuses"])
    if FAILED.intersection(states):
        return "failed"
    if len(states) != checks["total_count"] + statuses["total_count"]:
        return "incomplete"
    if "cancelled" in states:
        return "cancelled"
    if set(states) - {"success", "neutral", "skipped"}:
        return "pending"
    return "passed" if "success" in states else "no passing checks"


def open_items(get, query):
    page = 1
    while True:
        items = get(f"{query}&per_page=100&page={page}")
        yield from items
        if len(items) < 100:
            return
        page += 1


def renovate_issues(get):
    # A blocked preset or failed lookup can leave no open dependency PRs.
    alerts, dashboard = [], None
    for item in open_items(get, "issues?state=open&creator=renovate%5Bbot%5D"):
        if "pull_request" in item:
            continue
        if item["title"] == "Action Required: Fix Renovate Configuration":
            alerts.append(item["number"])
        elif item["title"] == "Dependency Dashboard":
            body = item.get("body") or ""
            dashboard = {
                "number": item["number"], "updated_at": item["updated_at"],
                "problems": "## Repository Problems" in body.splitlines(),
                "rerun_requested": "[x] <!-- manual job -->" in body.lower(),
            }
    return {"renovate_config_issues": alerts, "renovate_dashboard": dashboard}


def renovate(get, now, stale_days):
    rows = []
    for pr in open_items(get, "pulls?state=open"):
        if not (pr["user"]["login"] == "renovate[bot]" or pr["head"]["ref"].startswith("renovate/")):
            continue
        sha = pr["head"]["sha"]
        checks = get(f"commits/{sha}/check-runs?per_page=100")
        statuses = get(f"commits/{sha}/status?per_page=100")
        age = seconds(pr["updated_at"], now) // 86400
        rows.append({
            "number": pr["number"], "head": sha,
            "state": check_state(checks, statuses),
            "days_since_update": age, "stale": age >= stale_days,
        })
    return rows


def latest_releases(runs):
    # The API lists newest runs first. Keep failures and in-progress runs visible.
    latest = {}
    for run in runs:
        filename = run["path"].split("/")[-1]
        if not (RELEASE.search(filename) or RELEASE.search(run["name"])):
            continue
        latest.setdefault(filename, {
            "run": run["id"], "sha": run["head_sha"],
            "state": run["conclusion"] or run["status"],
        })
    return latest


def workflow_inventory(get, ref, pin):
    folder = "contents/.github/workflows"
    files = get(f"{folder}?ref={ref}")
    report = {"lock_present": any(f["name"] == "actions.lock" for f in files)}
    if pin:
        provider, wanted = pin.split("@")
        pattern = re.compile(r"^\s*(?:-\s*)?uses:\s*['\"]?" + re.escape(provider)
                             + r"/\.github/workflows/[^@\s]+@([^\s'\"#]+)", re.M | re.I)
        refs = set()
        for entry in files:
            name = entry["name"]
            if name.endswith((".yml", ".yaml")):
                content = get(f"{folder}/{quote(name, safe='')}?ref={ref}")
                if content["encoding"] != "base64":
                    raise ValueError("workflow too large")
                text = base64.b64decode(content["content"]).decode()
                refs.update(pattern.findall(text))
        report["provider_refs"] = sorted(refs)
        report["other_refs"] = sorted(refs - {wanted})
    return report


def report(repo, count, stale_days, pin=None, request=api):
    if not re.fullmatch(REPO, repo) or repo.split("/")[1] in {".", ".."}:
        raise ValueError("invalid repository")
    root = f"repos/{repo}"

    def get(suffix):
        return request(f"{root}/{suffix}")

    branch = quote(request(root)["default_branch"], safe="")
    head = get(f"commits/{branch}")["sha"]
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    runs = get(f"actions/runs?event=pull_request&per_page={count}")["workflow_runs"]
    jobs_by_run = {}
    for run in runs:
        batch = get(f"actions/runs/{run['id']}/jobs?per_page=100")
        if len(batch["jobs"]) != batch["total_count"]:
            raise ValueError("incomplete job list")
        jobs_by_run[run["id"]] = batch["jobs"]
    pushes = get(f"actions/runs?event=push&branch={branch}&per_page=50")["workflow_runs"]
    return {
        "repo": repo, "as_of": now, "default_head": head,
        "ci": describe_runs(runs, jobs_by_run, now),
        "renovate": renovate(get, now, stale_days),
        **renovate_issues(get),
        "releases": latest_releases(pushes),
        "workflows": workflow_inventory(get, head, pin),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repositories", nargs="+", metavar="OWNER/REPO")
    parser.add_argument("--limit", default=10, type=int, help="PR workflow runs per repository (1–100)")
    parser.add_argument("--stale-days", default=7, type=int)
    parser.add_argument("--workflow-pin", metavar="OWNER/REPO@SHA", help="compare literal workflow references")
    args = parser.parse_args()
    if not 1 <= args.limit <= 100 or args.stale_days < 1:
        parser.error("limit must be 1–100 and stale days must be positive")
    if args.workflow_pin and not re.fullmatch(REPO + "@" + SHA, args.workflow_pin):
        parser.error("supply the provider and full 40-character lowercase commit SHA")
    results = []
    failed = False
    for repo in dict.fromkeys(args.repositories):
        try:
            results.append(report(repo, args.limit, args.stale_days, args.workflow_pin))
        except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as exc:
            # Do not print request bodies, tokens, command output or workflow text.
            results.append({"repo": repo, "error": type(exc).__name__})
            failed = True
    print(json.dumps(results, indent=2))
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
