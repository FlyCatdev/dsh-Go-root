#!/usr/bin/env python3
"""Own-fork upstream sync. Execute only this trusted helper, never candidate code."""
import argparse
import contextlib
import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from urllib.parse import quote

REPOSITORY = "FlyCatdev/dsh-Go-root"
UPSTREAM = "ccch1mneyyy/dsh-Go"
CI_PATH = ".github/workflows/ci.yml"
APK_PATH = ".github/workflows/android-root-apk.yml"
APK_NAME = "Android Root APK"
SHA = re.compile(r"[0-9a-f]{40}")
CONTROLS = (
    ".github/workflows", "tooling/root_apk_release.py", "tooling/test_root_apk_release.py",
    "tooling/RootApkCertificateVerifier.java", "tooling/root_upstream_sync.py",
    "tooling/test_root_upstream_sync.py", "docs/root-upstream-sync.md", "docs/root-upstream-sync.en.md",
)
PHONE = "app/android/app/src/main/kotlin/io/github/ccch1mneyyy/dsh_app/phone/"
TESTS = "app/android/app/src/test/kotlin/io/github/ccch1mneyyy/dsh_app/phone/shell/"
ROOT_CONTRACT = {
    PHONE + "shell/ShellRootBackend.kt": ("fun current(", "fun start("),
    PHONE + "shell/ShellRootProcess.kt": ("shellRootCommand(", "AndroidShellMain"),
    PHONE + "shell/AndroidShellController.kt": ('"root" -> root.current', "allowRootStart"),
    PHONE + "shell/ShellProtocol.kt": ('"root"', "uid == 0"),
    PHONE + "PhoneAndroidShell.kt": ('backend == "root" && uid == 0', '$GRANT:$backend:$uid'),
    "app/lib/phone/android_shell_channel.dart": ("'root' => root",),
    "app/lib/ui/phone/android_shell_page.dart": ("AndroidShellBackend.root", "_connectRoot"),
    TESTS + "ShellRootBackendTest.kt": ("class ShellRootBackendTest",),
    TESTS + "ShellRootProcessTest.kt": ("class ShellRootProcessTest",),
}


class SyncError(Exception):
    pass


def require(value, message):
    if not value:
        raise SyncError(message)


def git_failure(args, stderr):
    # Classify known failures without ever echoing remote URLs, credentials or source output.
    operation = next((item for item in args if item in {
        "merge", "push", "fetch", "worktree", "restore", "commit", "show", "rev-parse", "merge-base"}), "operation")
    error = (stderr or "").lower()
    if any(value in error for value in ("identity unknown", "unable to auto-detect email", "tell me who you are", "empty ident name")):
        reason = "runner Git identity is missing; command-local bot identity is required"
    elif "workflow" in error and any(value in error for value in ("permission", "refusing", "not allowed", "without")):
        reason = "GitHub denied workflow-file permission; stop without credential fallback or force"
    elif any(value in error for value in ("non-fast-forward", "fetch first", "stale info")):
        reason = "remote reference changed or is not a fast-forward; no overwrite attempted"
    elif any(value in error for value in ("authentication failed", "permission denied", "could not read username", "returned error: 403", "returned error: 401", "resource not accessible by integration")):
        reason = "Git authentication or permission was denied; no local OAuth fallback"
    elif "unrelated histories" in error:
        reason = "histories cannot be merged automatically; manual review required"
    elif any(value in error for value in ("could not resolve host", "failed to connect", "timed out", "tls connection", "gnutls")):
        reason = "Git network connection failed or timed out; inspect connectivity"
    else:
        reason = "operation failed; inspect the pinned inputs manually, no force or permission bypass"
    return "Git " + operation + " failed: " + reason


def git(repo, *args, check=True):
    result = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "credential.helper=",
                             "-c", "user.name=github-actions[bot]",
                             "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
                             "-c", "commit.gpgsign=false", *args], cwd=repo,
                            capture_output=True, text=True, timeout=300,
                            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    if check and result.returncode:
        raise SyncError(git_failure(args, result.stderr))
    return result.stdout.strip() if check else result


def read_at(repo, sha, path):
    return git(repo, "show", sha + ":" + path)


def check_root(repo, sha):
    for path, snippets in ROOT_CONTRACT.items():
        source = read_at(repo, sha, path)
        require(all(value in source for value in snippets), "Root source contract changed: " + path)


def message(base, upstream):
    return ("Sync upstream main into personal Root fork\n\nRoot-Upstream-Sync: 1\n"
            "Root-Base-SHA: " + base + "\nRoot-Upstream-SHA: " + upstream)


def branch_name(base, upstream):
    return "automation/root-upstream-candidate-" + base[:12] + "-" + upstream[:12]


def validate_candidate(repo, candidate, base, upstream):
    require(git(repo, "show", "-s", "--format=%P", candidate).split() == [base, upstream],
            "Candidate parents do not match captured main/upstream")
    require(read_commit_message(repo, candidate) == message(base, upstream), "Candidate is not owned by this sync")
    for path in CONTROLS:
        require(git(repo, "rev-parse", candidate + ":" + path) == git(repo, "rev-parse", base + ":" + path),
                "Fork control changed: " + path)
    check_root(repo, candidate)


def read_commit_message(repo, sha):
    return git(repo, "show", "-s", "--format=%B", sha)


@contextlib.contextmanager
def merge_candidate(repo, base, upstream):
    """Only Git runs in the disposable worktree. No generators, hooks or source imports."""
    for sha in (base, upstream):
        require(SHA.fullmatch(sha), "Invalid captured commit SHA")
    with tempfile.TemporaryDirectory(prefix="root-upstream-sync-") as temporary:
        work = Path(temporary).resolve() / "candidate"
        git(repo, "worktree", "add", "--detach", str(work), base)
        try:
            merged = git(work, "merge", "--no-commit", "--no-ff", upstream, check=False)
            if merged.returncode not in (0, 1):
                raise SyncError(git_failure(("merge",), merged.stderr))
            merge_head = git(work, "rev-parse", "--verify", "MERGE_HEAD", check=False)
            require(merge_head.returncode == 0 and merge_head.stdout.strip() == upstream,
                    "Pinned merge did not retain the expected MERGE_HEAD; stop for manual review")
            # These are explicitly fork-owned controls, not a blanket --ours policy.
            git(work, "restore", "--source=" + base, "--staged", "--worktree", "--", *CONTROLS)
            conflicts = git(work, "diff", "--name-only", "--diff-filter=U")
            require(not conflicts, "Unexpected merge conflicts; main unchanged: " + json.dumps(conflicts.splitlines()))
            now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            result = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false",
                                     "-c", "user.name=github-actions[bot]",
                                     "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
                                     "commit", "-m", message(base, upstream)], cwd=work, capture_output=True, text=True,
                                    env={**os.environ, "GIT_AUTHOR_DATE": now, "GIT_COMMITTER_DATE": now})
            require(result.returncode == 0, "Candidate commit failed")
            candidate = git(work, "rev-parse", "HEAD")
            validate_candidate(repo, candidate, base, upstream)
            yield candidate
        finally:
            # Only remove this helper's own disposable worktree; never force-update a ref.
            require(work.parent == Path(temporary).resolve(), "Unexpected temporary worktree path")
            git(repo, "worktree", "remove", "--force", str(work))


class GitHub:
    def api(self, method, path, payload=None, missing=False):
        require(os.environ.get("GH_TOKEN"), "Only the ephemeral job token may authenticate; no local OAuth fallback")
        args = ["gh", "api", "--method", method, "repos/" + REPOSITORY + "/" + path]
        if payload is not None:
            args += ["--input", "-"]
        result = subprocess.run(args, input=json.dumps(payload) if payload is not None else None,
                                capture_output=True, text=True, timeout=120)
        if result.returncode:
            if missing and "(HTTP 404)" in result.stderr:
                return None
            raise SyncError("GitHub request failed; inspect permissions/network, never force or replace credentials")
        return json.loads(result.stdout) if result.stdout.strip() else None

    def ref(self, branch):
        row = self.api("GET", "git/ref/heads/" + branch, missing=True)
        return row["object"]["sha"] if row is not None else None

    def upstream(self):
        require(os.environ.get("GH_TOKEN"), "Only the ephemeral job token may authenticate; no local OAuth fallback")
        result = subprocess.run(["git", "-c", "credential.helper=", "ls-remote", "--exit-code",
                                 "https://github.com/" + UPSTREAM + ".git", "refs/heads/main"],
                                capture_output=True, text=True, timeout=300, check=True,
                                env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
        fields = result.stdout.strip().split()
        require(len(fields) == 2 and SHA.fullmatch(fields[0]) and fields[1] == "refs/heads/main",
                "Invalid upstream main SHA")
        return fields[0]

    def push_candidate(self, repo, branch, sha):
        # gh's credential helper consumes only the job's GH_TOKEN; persist no credential config.
        require(os.environ.get("GH_TOKEN"), "The job GITHUB_TOKEN must be supplied as GH_TOKEN")
        git(repo, "-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential",
            "push", "https://github.com/" + REPOSITORY + ".git", sha + ":refs/heads/" + branch)
        require(self.ref(branch) == sha, "Candidate remote verification failed")

    def promote(self, base, candidate):
        require(self.ref("main") == base, "Main moved during candidate validation; no promotion")
        # GitHub enforces the non-force FF too if main changes after the comparison.
        self.api("PATCH", "git/refs/heads/main", {"sha": candidate, "force": False})
        require(self.ref("main") == candidate, "Main promotion was not confirmed")

    def workflow(self):
        row = self.api("GET", "actions/workflows/ci.yml")
        require(row.get("path") == CI_PATH and row.get("state") == "active", "Trusted CI workflow is unavailable")
        return row["id"]

    def root_workflow(self):
        row = self.api("GET", "actions/workflows/android-root-apk.yml")
        require(row.get("path") == APK_PATH and row.get("name") == APK_NAME and
                row.get("state") == "active" and type(row.get("id")) is int,
                "Trusted Root APK workflow is unavailable")
        return row["id"]

    def runs(self, workflow, branch, sha):
        path = ("actions/workflows/" + str(workflow) + "/runs?branch=" + quote(branch, safe="") +
                "&head_sha=" + sha + "&per_page=100")
        return self.api("GET", path)["workflow_runs"]


def select_run(rows, workflow, branch, sha):
    events = {"push", "workflow_dispatch"} if branch == "main" else {"workflow_dispatch"}
    matches = [row for row in rows if row.get("workflow_id") == workflow and row.get("head_branch") == branch
               and row.get("head_sha") == sha and row.get("event") in events
               and row.get("head_repository", {}).get("full_name") == REPOSITORY]
    return max(matches, key=lambda row: row["id"]) if matches else None


def ensure_ci(api, workflow, branch, sha, wait=False, timeout=2400, clock=None, sleep=None, deadline=None):
    clock = clock or time.monotonic
    sleep = sleep or time.sleep
    deadline = clock() + timeout if deadline is None else deadline
    row = select_run(api.runs(workflow, branch, sha), workflow, branch, sha)
    if row is None:
        require(clock() < deadline, "Shared reconciliation deadline exceeded; resume on the next check")
        require(api.ref(branch) == sha, "CI source branch moved; stop instead of dispatching another SHA")
        api.api("POST", "actions/workflows/" + str(workflow) + "/dispatches", {"ref": branch})
        # Dispatch is asynchronous. Discover, do not dispatch again after an uncertain timeout.
        discover = min(deadline, clock() + 120)
        while row is None and clock() < discover:
            sleep(5)
            row = select_run(api.runs(workflow, branch, sha), workflow, branch, sha)
        require(row is not None, "CI dispatch submitted but run not registered; inspect before retry")
    while True:
        require(row.get("head_sha") == sha and row.get("head_branch") == branch and row.get("workflow_id") == workflow,
                "CI identity changed")
        if row["status"] == "completed":
            require(row["conclusion"] == "success", "CI did not succeed; inspect/rerun failed CI manually: " + str(row["id"]))
            return row
        if not wait:
            return row
        require(clock() < deadline, "Shared CI deadline exceeded; next check reconciles the current main")
        sleep(20)
        row = api.api("GET", "actions/runs/" + str(row["id"]))
        require(select_run([row], workflow, branch, sha) is not None, "CI is not the expected own-fork run")


def select_root_run(rows, workflow, sha):
    # workflow_run's default-branch head alone is NOT its actual build source. Only
    # publishing runs have this canonical title, computed by our protected workflow.
    matches = [row for row in rows if row.get("workflow_id") == workflow and
               row.get("head_branch") == "main" and row.get("head_sha") == sha and
               row.get("event") in {"workflow_dispatch", "workflow_run"} and
               row.get("display_title") == "Root APK " + sha and
               row.get("repository", {}).get("full_name") == REPOSITORY and
               row.get("head_repository", {}).get("full_name") == REPOSITORY]
    return max(matches, key=lambda row: row["id"]) if matches else None


def ensure_root_apk(api, sha, deadline, clock=None, sleep=None):
    clock = clock or time.monotonic
    sleep = sleep or time.sleep
    require(api.ref("main") == sha, "Main moved before Root APK reconciliation; stop and recover next check")
    require(clock() < deadline, "Shared reconciliation deadline exceeded before Root APK discovery")
    workflow = api.root_workflow()
    row = select_root_run(api.runs(workflow, "main", sha), workflow, sha)
    if row is None:
        require(clock() < deadline, "Shared reconciliation deadline exceeded before Root APK dispatch")
        require(api.ref("main") == sha, "Main moved before Root APK dispatch; no different-source request")
        api.api("POST", "actions/workflows/" + str(workflow) + "/dispatches",
                {"ref": "main", "inputs": {"publish": "true", "expected_source_sha": sha}})
        discover = min(deadline, clock() + 120)
        while row is None and clock() < discover:
            sleep(5)
            require(api.ref("main") == sha, "Main moved during Root APK dispatch; inspect expected-source guard")
            row = select_root_run(api.runs(workflow, "main", sha), workflow, sha)
        require(row is not None, "Root APK dispatch submitted but exact-source run not registered; inspect before retry")
    if row["status"] == "completed":
        require(row["conclusion"] == "success", "Root APK run did not succeed; inspect/rerun it manually: " + str(row["id"]))
    return row


def reconcile_main(api, workflow, sha, deadline):
    main_ci = ensure_ci(api, workflow, "main", sha, wait=True, deadline=deadline)
    require(main_ci["conclusion"] == "success", "Root APK requires successful exact-source main CI")
    root = ensure_root_apk(api, sha, deadline)
    return {"main_ci": main_ci["id"], "root_apk": root["id"], "root_apk_status": root["status"]}


def synchronize(repo, api, source_sha, timeout=2400):
    deadline = time.monotonic() + timeout
    require(git(repo, "rev-parse", "HEAD") == source_sha, "Helper checkout is not its trusted source SHA")
    require(not git(repo, "status", "--porcelain"), "Trusted helper checkout must be clean")
    base = api.ref("main")
    require(base == source_sha, "Main advanced since this workflow started; retry next schedule")
    upstream = api.upstream()
    git(repo, "fetch", "--no-tags", "https://github.com/" + UPSTREAM + ".git", upstream)
    check_root(repo, base)
    workflow = api.workflow()
    if git(repo, "merge-base", "--is-ancestor", upstream, base, check=False).returncode == 0:
        ready = reconcile_main(api, workflow, base, deadline)
        return {"state": "upstream-present", "main_sha": base, "upstream_sha": upstream, **ready}
    # Recover an already-green main's missing APK before considering a newer upstream,
    # so repeated promotions cannot starve APK dispatch when CI consumes the budget.
    existing = select_run(api.runs(workflow, "main", base), workflow, "main", base)
    if existing is not None and existing["status"] == "completed" and existing["conclusion"] == "success":
        ensure_root_apk(api, base, deadline)
    branch = branch_name(base, upstream)
    candidate = api.ref(branch)
    if candidate is not None:
        git(repo, "fetch", "--no-tags", "https://github.com/" + REPOSITORY + ".git", candidate)
        validate_candidate(repo, candidate, base, upstream)
        with merge_candidate(repo, base, upstream) as expected:
            require(git(repo, "rev-parse", candidate + "^{tree}") == git(repo, "rev-parse", expected + "^{tree}"),
                    "Existing candidate tree differs from the pinned merge; never overwrite or promote")
    else:
        with merge_candidate(repo, base, upstream) as candidate:
            require(api.ref(branch) is None, "Candidate ref appeared; inspect instead of overwriting")
            require(time.monotonic() < deadline, "Shared reconciliation deadline exceeded before candidate push")
            api.push_candidate(repo, branch, candidate)
    checked = ensure_ci(api, workflow, branch, candidate, wait=True, deadline=deadline)
    require(checked["conclusion"] == "success", "Candidate CI is not successful")
    validate_candidate(repo, candidate, base, upstream)
    require(time.monotonic() < deadline, "Shared reconciliation deadline exceeded before main promotion")
    api.promote(base, candidate)
    ready = reconcile_main(api, workflow, candidate, deadline)
    return {"state": "promoted", "main_sha": candidate, "upstream_sha": upstream,
            "candidate": branch, "candidate_ci": checked["id"], **ready}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--ref", required=True)
    parser.add_argument("--source-sha", required=True)
    parser.add_argument("--timeout", type=int, default=2400)
    args = parser.parse_args()
    try:
        require(args.repository == REPOSITORY and args.ref == "refs/heads/main", "Only the own-fork main watcher may sync")
        require(os.environ.get("GITHUB_ACTIONS") == "true" and os.environ.get("GH_TOKEN"),
                "Run inside the trusted GitHub job with its ephemeral token; never use phone credentials")
        require(SHA.fullmatch(args.source_sha), "Invalid source SHA")
        require(60 <= args.timeout <= 2700, "Invalid bounded CI timeout")
        result = synchronize(Path.cwd(), GitHub(), args.source_sha, args.timeout)
        print(json.dumps(result, sort_keys=True))
        summary = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary:
            with open(summary, "a", encoding="utf-8") as stream:
                stream.write("## Root upstream sync\n\n```json\n" + json.dumps(result, indent=2) + "\n```\n")
    except (SyncError, OSError, subprocess.SubprocessError, ValueError) as error:
        print("root-upstream-sync: " + (str(error) if isinstance(error, SyncError) else type(error).__name__), file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
