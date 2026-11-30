import contextlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location("root_upstream_sync", Path(__file__).with_name("root_upstream_sync.py"))
sync = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sync)


def command(repo, *args):
    return subprocess.check_output(["git", *args], cwd=repo, text=True, stderr=subprocess.DEVNULL).strip()


def write(repo, name, value):
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value)


def commit(repo, message):
    command(repo, "add", "--all")  # Only the disposable fixture repository.
    command(repo, "commit", "-m", message)
    return command(repo, "rev-parse", "HEAD")


class Toy:
    def __init__(self, root):
        self.path = root / "fixture"
        self.path.mkdir()
        command(self.path, "init", "-b", "main")
        command(self.path, "config", "user.name", "Offline test")
        command(self.path, "config", "user.email", "offline@example.invalid")
        command(self.path, "config", "commit.gpgsign", "false")
        for path in sync.CONTROLS:
            if path == ".github/workflows":
                write(self.path, path + "/ci.yml", "trusted CI\n")
            else:
                write(self.path, path, "trusted control\n")
        for path, snippets in sync.ROOT_CONTRACT.items():
            write(self.path, path, "\n".join(snippets) + "\n")
        write(self.path, "app.txt", "base\n")
        self.common = commit(self.path, "common")
        command(self.path, "branch", "upstream")
        write(self.path, "personal.txt", "Root fork data\n")
        self.base = commit(self.path, "Root fork")

    def upstream(self, changes):
        command(self.path, "checkout", "upstream")
        for path, value in changes.items():
            if value is None:
                (self.path / path).unlink()
            else:
                write(self.path, path, value)
        sha = commit(self.path, "upstream update")
        command(self.path, "checkout", "main")
        return sha


def run_row(branch, sha, status="completed", conclusion="success", number=10):
    return {"id": number, "workflow_id": 7, "head_branch": branch, "head_sha": sha,
            "event": "workflow_dispatch", "head_repository": {"full_name": sync.REPOSITORY},
            "status": status, "conclusion": conclusion}


def apk_row(sha, status="completed", conclusion="success", number=20, event="workflow_dispatch"):
    return {"id": number, "workflow_id": 8, "head_branch": "main", "head_sha": sha,
            "event": event, "head_repository": {"full_name": sync.REPOSITORY},
            "repository": {"full_name": sync.REPOSITORY}, "display_title": "Root APK " + sha,
            "status": status, "conclusion": conclusion}


class FakeAPI:
    def __init__(self, base, upstream):
        self.refs = {"main": base}
        self.upstream_sha = upstream
        self.rows = [run_row("main", base, number=1), apk_row(base, number=2)]
        self.posts = []
        self.pushed = []
        self.promotions = []
        self.before_promote = None
        self.next_conclusion = "success"

    def ref(self, name): return self.refs.get(name)
    def upstream(self): return self.upstream_sha
    def workflow(self): return 7
    def root_workflow(self): return 8
    def runs(self, workflow, branch, sha): return self.rows

    def api(self, method, path, payload=None, **kwargs):
        if method == "POST" and path.endswith("/dispatches"):
            self.posts.append((path, payload))
            branch = payload["ref"]
            if path.split("/")[2] == "8":
                assert payload["inputs"] == {"publish": "true", "expected_source_sha": self.refs[branch]}
                self.rows.append(apk_row(self.refs[branch], conclusion=self.next_conclusion,
                                         number=10 + len(self.rows)))
            else:
                self.rows.append(run_row(branch, self.refs[branch], conclusion=self.next_conclusion,
                                         number=10 + len(self.rows)))
            return None
        if method == "GET" and path.startswith("actions/runs/"):
            return next(row for row in self.rows if str(row["id"]) == path.split("/")[-1])
        raise AssertionError("Unexpected mocked GitHub operation: " + method + " " + path)

    def push_candidate(self, repo, branch, sha):
        if branch in self.refs: raise AssertionError("Candidate ref must not be overwritten")
        self.refs[branch] = sha
        self.pushed.append((branch, sha))

    def promote(self, base, candidate):
        if self.before_promote: self.before_promote(self)
        sync.require(self.refs["main"] == base, "Main moved during candidate validation; no promotion")
        self.refs["main"] = candidate
        self.promotions.append((base, candidate))


class RootUpstreamSyncTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="offline-root-sync-test-")
        self.addCleanup(self.temp.cleanup)
        self.toy = Toy(Path(self.temp.name))
        # Never fetch/push a real remote in these tests. All objects already belong to the toy repo.
        actual = sync.git
        def offline(repo, *args, **kwargs):
            if args and args[0] == "fetch": return ""
            return actual(repo, *args, **kwargs)
        self.git_patch = patch.object(sync, "git", side_effect=offline)
        self.git_patch.start(); self.addCleanup(self.git_patch.stop)
        self.sleep_patch = patch.object(sync.time, "sleep", return_value=None)
        self.sleep_patch.start(); self.addCleanup(self.sleep_patch.stop)

    def test_merge_works_without_any_local_global_or_system_git_identity(self):
        upstream = self.toy.upstream({"app.txt": "fresh runner update\n"})
        command(self.toy.path, "config", "--unset-all", "user.name")
        command(self.toy.path, "config", "--unset-all", "user.email")
        command(self.toy.path, "config", "user.useConfigOnly", "true")
        home = Path(self.temp.name) / "fresh-home"; home.mkdir()
        environment = {key: value for key, value in sync.os.environ.items()
                       if not key.startswith(("GIT_AUTHOR_", "GIT_COMMITTER_", "GIT_CONFIG_")) and key != "EMAIL"}
        environment.update(HOME=str(home), XDG_CONFIG_HOME=str(home / ".config"),
                           GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null", GIT_CONFIG_NOSYSTEM="1", LC_ALL="C")
        with patch.dict(sync.os.environ, environment, clear=True):
            for key in ["user.name", "user.email"]:
                missing = subprocess.run(["git", "config", "--get", key], cwd=self.toy.path, capture_output=True, text=True)
                self.assertNotEqual(0, missing.returncode)
            # Reproduce the missing-identity prerequisite independently of host autodetection.
            raw_work = Path(self.temp.name) / "raw-no-identity"
            command(self.toy.path, "worktree", "add", "--detach", str(raw_work), self.toy.base)
            try:
                raw = subprocess.run(["git", "merge", "--no-commit", "--no-ff", upstream], cwd=raw_work,
                                     capture_output=True, text=True)
                self.assertNotEqual(0, raw.returncode)
                self.assertIn("identity", sync.git_failure(("merge",), raw.stderr))
            finally:
                command(self.toy.path, "worktree", "remove", "--force", str(raw_work))
            with sync.merge_candidate(self.toy.path, self.toy.base, upstream) as candidate:
                self.assertEqual("fresh runner update", sync.read_at(self.toy.path, candidate, "app.txt"))
                self.assertEqual("github-actions[bot]", command(self.toy.path, "show", "-s", "--format=%cn", candidate))
            for key in ["user.name", "user.email"]:
                missing = subprocess.run(["git", "config", "--get", key], cwd=self.toy.path, capture_output=True, text=True)
                self.assertNotEqual(0, missing.returncode)  # Command-local settings are not persisted.

    def test_git_error_categories_never_echo_stderr_credentials_or_urls(self):
        secret = "https://x-access-token:DO_NOT_ECHO_TOKEN@github.com/example/private.git"
        cases = [("Committer identity unknown", "runner Git identity"),
                 ("refusing to update workflow without workflow permission", "workflow-file permission"),
                 ("fatal: Authentication failed", "authentication or permission"),
                 ("fatal: returned error: 403", "authentication or permission"),
                 ("! [rejected] main -> main (non-fast-forward)", "not a fast-forward"),
                 ("fatal: refusing to merge unrelated histories", "histories cannot"),
                 ("fatal: Failed to connect", "network connection"),
                 ("fatal: unknown internal detail", "inspect the pinned inputs")]
        for stderr, category in cases:
            result = sync.git_failure(("-c", "credential.helper=", "push", secret), stderr + "\n" + secret)
            self.assertIn(category, result); self.assertIn("Git push failed", result)
            self.assertNotIn("DO_NOT_ECHO_TOKEN", result); self.assertNotIn("https://", result)
            self.assertLess(len(result), 220)

    def test_cli_failure_reports_original_safe_reason_without_nameerror(self):
        arguments = ["root_upstream_sync.py", "--repository", sync.REPOSITORY, "--ref", "refs/heads/main",
                     "--source-sha", "a" * 40]
        captured = io.StringIO()
        with patch.object(sync.sys, "argv", arguments), patch.dict(sync.os.environ, {"GITHUB_ACTIONS": "true", "GH_TOKEN": "synthetic-only"}), \
                patch.object(sync, "synchronize", side_effect=sync.SyncError("Git merge failed: runner Git identity is missing")), \
                contextlib.redirect_stderr(captured):
            with self.assertRaises(SystemExit) as stopped: sync.main()
        self.assertEqual(1, stopped.exception.code)
        self.assertIn("root-upstream-sync: Git merge failed", captured.getvalue())
        self.assertNotIn("NameError", captured.getvalue()); self.assertNotIn("Traceback", captured.getvalue())

    def test_no_update_still_reconciles_missing_main_ci_after_previous_promotion(self):
        api = FakeAPI(self.toy.base, self.toy.common); api.rows = []
        result = sync.synchronize(self.toy.path, api, self.toy.base)
        self.assertEqual("upstream-present", result["state"])
        self.assertEqual(["actions/workflows/7/dispatches", "actions/workflows/8/dispatches"], [path for path, _ in api.posts])
        self.assertIn("root_apk", result)
        self.assertFalse(api.pushed); self.assertFalse(api.promotions)

    def test_no_update_deduplicates_successful_main_push_ci(self):
        api = FakeAPI(self.toy.base, self.toy.common)
        row = run_row("main", self.toy.base); row["event"] = "push"; api.rows.append(row)
        sync.synchronize(self.toy.path, api, self.toy.base)
        self.assertFalse(api.posts)

    def test_clean_merge_preserves_owned_controls_and_dispatches_both_exact_cis(self):
        upstream = self.toy.upstream({"app.txt": "new upstream\n", ".github/workflows/ci.yml": "upstream CI\n",
                                      ".github/workflows/new-upstream.yml": "must not run\n",
                                      "tooling/root_apk_release.py": "untrusted replacement\n"})
        api = FakeAPI(self.toy.base, upstream)
        result = sync.synchronize(self.toy.path, api, self.toy.base)
        candidate = result["main_sha"]
        self.assertEqual("promoted", result["state"])
        self.assertEqual("new upstream", sync.read_at(self.toy.path, candidate, "app.txt"))
        self.assertEqual("trusted CI", sync.read_at(self.toy.path, candidate, ".github/workflows/ci.yml"))
        self.assertEqual("trusted control", sync.read_at(self.toy.path, candidate, "tooling/root_apk_release.py"))
        self.assertNotIn("new-upstream.yml", command(self.toy.path, "ls-tree", "-r", candidate, ".github/workflows"))
        self.assertEqual([self.toy.base, upstream], command(self.toy.path, "show", "-s", "--format=%P", candidate).split())
        self.assertEqual([result["candidate"], "main", "main"], [body["ref"] for _, body in api.posts])
        self.assertEqual("actions/workflows/8/dispatches", api.posts[-1][0])
        self.assertEqual(self.toy.base, command(self.toy.path, "rev-parse", "HEAD"))
        self.assertEqual("", command(self.toy.path, "status", "--porcelain"))

    def test_unexpected_conflict_stops_without_main_write(self):
        write(self.toy.path, "app.txt", "own edit\n")
        base = commit(self.toy.path, "own app edit")
        upstream = self.toy.upstream({"app.txt": "conflicting upstream\n"})
        api = FakeAPI(base, upstream)
        with self.assertRaisesRegex(sync.SyncError, "Unexpected merge conflicts"):
            sync.synchronize(self.toy.path, api, base)
        self.assertEqual(base, api.ref("main")); self.assertFalse(api.pushed); self.assertFalse(api.posts)
        self.assertEqual("own edit", (self.toy.path / "app.txt").read_text().strip())

    def test_missing_root_contract_stops_before_candidate_push(self):
        path = next(iter(sync.ROOT_CONTRACT))
        upstream = self.toy.upstream({path: None})
        api = FakeAPI(self.toy.base, upstream)
        with self.assertRaises(sync.SyncError): sync.synchronize(self.toy.path, api, self.toy.base)
        self.assertFalse(api.pushed); self.assertFalse(api.promotions)

    def test_failed_candidate_ci_is_not_automatically_retried_or_promoted(self):
        upstream = self.toy.upstream({"app.txt": "upstream\n"})
        api = FakeAPI(self.toy.base, upstream); api.next_conclusion = "failure"
        for _ in range(2):
            with self.assertRaisesRegex(sync.SyncError, "CI did not succeed"):
                sync.synchronize(self.toy.path, api, self.toy.base)
        self.assertEqual(1, len(api.pushed)); self.assertEqual(1, len(api.posts)); self.assertFalse(api.promotions)

    def test_reuses_exact_candidate_and_successful_ci_after_manual_ci_recovery(self):
        upstream = self.toy.upstream({"app.txt": "upstream\n"})
        api = FakeAPI(self.toy.base, upstream); api.next_conclusion = "failure"
        with self.assertRaises(sync.SyncError): sync.synchronize(self.toy.path, api, self.toy.base)
        next(row for row in api.rows if row["workflow_id"] == 7 and row["head_branch"] != "main")["conclusion"] = "success"
        api.next_conclusion = "success"
        result = sync.synchronize(self.toy.path, api, self.toy.base)
        self.assertEqual("promoted", result["state"])
        self.assertEqual(1, len(api.pushed)); self.assertEqual(3, len(api.posts))

    def test_candidate_branch_collision_is_not_overwritten(self):
        upstream = self.toy.upstream({"app.txt": "upstream\n"})
        api = FakeAPI(self.toy.base, upstream)
        api.refs[sync.branch_name(self.toy.base, upstream)] = self.toy.base
        with self.assertRaisesRegex(sync.SyncError, "Candidate parents"):
            sync.synchronize(self.toy.path, api, self.toy.base)
        self.assertFalse(api.pushed); self.assertFalse(api.promotions)

    def test_candidate_same_parents_and_message_cannot_hide_extra_tree_changes(self):
        upstream = self.toy.upstream({"app.txt": "upstream\n"})
        api = FakeAPI(self.toy.base, upstream); api.next_conclusion = "failure"
        with self.assertRaises(sync.SyncError): sync.synchronize(self.toy.path, api, self.toy.base)
        branch, original = api.pushed[0]
        with tempfile.TemporaryDirectory(prefix="owned-candidate-tamper-") as directory:
            work = Path(directory) / "work"
            command(self.toy.path, "worktree", "add", "--detach", str(work), original)
            try:
                write(work, "app.txt", "not the upstream merge\n")
                command(work, "add", "app.txt")
                command(work, "commit", "--amend", "--no-edit")
                api.refs[branch] = command(work, "rev-parse", "HEAD")
            finally:
                command(self.toy.path, "worktree", "remove", "--force", str(work))
        with self.assertRaisesRegex(sync.SyncError, "tree differs"):
            sync.synchronize(self.toy.path, api, self.toy.base)
        self.assertEqual(1, len(api.posts)); self.assertFalse(api.promotions)

    def test_main_movement_blocks_promotion_after_successful_ci(self):
        upstream = self.toy.upstream({"app.txt": "upstream\n"})
        api = FakeAPI(self.toy.base, upstream)
        api.before_promote = lambda value: value.refs.update(main=self.toy.common)
        with self.assertRaisesRegex(sync.SyncError, "Main moved"):
            sync.synchronize(self.toy.path, api, self.toy.base)
        self.assertFalse(api.promotions)

    def test_real_api_promotion_checks_expected_base_and_never_forces(self):
        api = sync.GitHub()
        with patch.object(api, "ref", return_value="b" * 40), patch.object(api, "api") as operation:
            with self.assertRaisesRegex(sync.SyncError, "Main moved"): api.promote("a" * 40, "c" * 40)
            operation.assert_not_called()
        with patch.object(api, "ref", side_effect=["a" * 40, "c" * 40]), patch.object(api, "api") as operation:
            api.promote("a" * 40, "c" * 40)
            self.assertEqual({"sha": "c" * 40, "force": False}, operation.call_args.args[2])

    def test_ci_identity_rejects_other_workflows_refs_repos_events_and_shas(self):
        good = run_row("main", self.toy.base)
        self.assertIs(good, sync.select_run([good], 7, "main", self.toy.base))
        for changes in [{"workflow_id": 8}, {"head_branch": "elsewhere"}, {"head_sha": "c" * 40},
                        {"event": "pull_request"}, {"head_repository": {"full_name": "someone/fork"}}]:
            self.assertIsNone(sync.select_run([{**good, **changes}], 7, "main", self.toy.base))

    def test_active_ci_is_reused_without_duplicate_dispatch(self):
        api = FakeAPI(self.toy.base, self.toy.common)
        api.rows.append(run_row("main", self.toy.base, status="queued", conclusion=None))
        self.assertEqual("queued", sync.ensure_ci(api, 7, "main", self.toy.base)["status"])
        self.assertFalse(api.posts)

    def test_missing_job_token_never_falls_back_to_phone_oauth(self):
        api = sync.GitHub()
        with patch.dict(sync.os.environ, {}, clear=True), patch.object(sync.subprocess, "run") as process:
            with self.assertRaisesRegex(sync.SyncError, "no local OAuth fallback"): api.api("GET", "git/ref/heads/main")
            with self.assertRaisesRegex(sync.SyncError, "no local OAuth fallback"): api.upstream()
            process.assert_not_called()

    def test_dirty_trusted_checkout_stops_before_remote_actions(self):
        write(self.toy.path, "uncommitted.txt", "user work\n")
        api = FakeAPI(self.toy.base, self.toy.common)
        with self.assertRaisesRegex(sync.SyncError, "must be clean"):
            sync.synchronize(self.toy.path, api, self.toy.base)
        self.assertFalse(api.posts); self.assertFalse(api.pushed)

    def test_dispatch_discovery_deadline_never_repeats_post(self):
        api = FakeAPI(self.toy.base, self.toy.common); api.rows = []
        calls = []
        api.api = lambda method, path, payload=None: calls.append((method, path, payload))
        elapsed = [0]
        def tick(seconds): elapsed[0] += seconds
        with self.assertRaisesRegex(sync.SyncError, "run not registered"):
            sync.ensure_ci(api, 7, "main", self.toy.base, timeout=6,
                           clock=lambda: elapsed[0], sleep=tick)
        self.assertEqual(1, len(calls))

    def test_no_update_green_main_recovers_missing_apk_with_explicit_publication(self):
        api = FakeAPI(self.toy.base, self.toy.common)
        api.rows = [run_row("main", self.toy.base)]
        result = sync.synchronize(self.toy.path, api, self.toy.base)
        self.assertEqual("upstream-present", result["state"])
        self.assertEqual(1, len(api.posts))
        self.assertEqual(("actions/workflows/8/dispatches", {"ref": "main", "inputs": {
            "publish": "true", "expected_source_sha": self.toy.base}}), api.posts[0])
        self.assertIn("root_apk", result); self.assertFalse(api.promotions)

    def test_existing_active_and_successful_apk_are_not_redispatched(self):
        for status, conclusion in [("queued", None), ("in_progress", None), ("completed", "success")]:
            api = FakeAPI(self.toy.base, self.toy.common)
            api.rows = [run_row("main", self.toy.base), apk_row(self.toy.base, status, conclusion)]
            result = sync.synchronize(self.toy.path, api, self.toy.base)
            self.assertEqual(status, result["root_apk_status"]); self.assertFalse(api.posts)

    def test_failed_apk_requires_manual_recovery_without_automatic_retry(self):
        api = FakeAPI(self.toy.base, self.toy.common)
        api.rows.append(apk_row(self.toy.base, conclusion="failure", number=99))
        for _ in range(2):
            with self.assertRaisesRegex(sync.SyncError, "Root APK run did not succeed"):
                sync.synchronize(self.toy.path, api, self.toy.base)
        self.assertFalse(api.posts); self.assertFalse(api.promotions)

    def test_root_run_identity_rejects_default_sha_wrong_actual_title_and_build_only(self):
        good = apk_row(self.toy.base)
        self.assertIs(good, sync.select_root_run([good], 8, self.toy.base))
        automatic = {**good, "event": "workflow_run"}
        self.assertIs(automatic, sync.select_root_run([automatic], 8, self.toy.base))
        invalid = [{"workflow_id": 9}, {"head_branch": "candidate"}, {"head_sha": "c" * 40},
                   {"repository": {"full_name": "someone/fork"}},
                   {"head_repository": {"full_name": "someone/fork"}}, {"event": "pull_request"},
                   {"event": "workflow_run", "display_title": "Root APK " + "c" * 40},
                   {"display_title": "Android Root APK"},
                   {"display_title": "Root APK build-only " + self.toy.base}]
        for fields in invalid:
            self.assertIsNone(sync.select_root_run([{**good, **fields}], 8, self.toy.base))

    def test_root_workflow_descriptor_binds_path_name_and_active_identity(self):
        api = sync.GitHub()
        good = {"path": sync.APK_PATH, "name": sync.APK_NAME, "state": "active", "id": 8}
        with patch.object(api, "api", return_value=good): self.assertEqual(8, api.root_workflow())
        for fields in [{"path": ".github/workflows/other.yml"}, {"name": "Other"}, {"state": "disabled_fork"}, {"id": True}]:
            with patch.object(api, "api", return_value={**good, **fields}):
                with self.assertRaisesRegex(sync.SyncError, "Root APK workflow"): api.root_workflow()

    def test_main_move_before_apk_post_stops_without_dispatch(self):
        api = FakeAPI(self.toy.base, self.toy.common)
        api.rows = [run_row("main", self.toy.base)]
        original = api.runs
        def move(workflow, branch, sha):
            if workflow == 8: api.refs["main"] = "c" * 40
            return original(workflow, branch, sha)
        api.runs = move
        with self.assertRaisesRegex(sync.SyncError, "Main moved before Root APK dispatch"):
            sync.synchronize(self.toy.path, api, self.toy.base)
        self.assertFalse(api.posts)

    def test_candidate_and_main_ci_share_one_budget_and_recovery_can_resume(self):
        upstream = self.toy.upstream({"app.txt": "new upstream\n"})
        api = FakeAPI(self.toy.base, upstream)
        elapsed = [0]; deadlines = []; real_ci = sync.ensure_ci
        def consume(*args, **kwargs):
            deadlines.append(kwargs["deadline"]); elapsed[0] += 7
            return real_ci(*args, **kwargs)
        with patch.object(sync.time, "monotonic", side_effect=lambda: elapsed[0]), patch.object(sync, "ensure_ci", side_effect=consume):
            with self.assertRaisesRegex(sync.SyncError, "Shared reconciliation deadline"):
                sync.synchronize(self.toy.path, api, self.toy.base, timeout=10)
        self.assertEqual([10, 10], deadlines)
        self.assertEqual(1, len(api.posts))  # Candidate CI only; no new budget for main or APK.
        self.assertEqual(1, len(api.promotions))  # Next check must reconcile this now-promoted main.

    def test_green_old_main_apk_recovery_is_not_starved_by_new_upstream(self):
        upstream = self.toy.upstream({"app.txt": "new upstream\n"})
        api = FakeAPI(self.toy.base, upstream)
        api.rows = [run_row("main", self.toy.base)]
        sync.synchronize(self.toy.path, api, self.toy.base)
        self.assertEqual("actions/workflows/8/dispatches", api.posts[0][0])
        self.assertEqual(self.toy.base, api.posts[0][1]["inputs"]["expected_source_sha"])

    def test_watcher_workflow_has_only_temporary_token_and_trusted_main_entry(self):
        text = (Path(__file__).resolve().parents[1] / ".github/workflows/root-upstream-sync.yml").read_text()
        self.assertIn("cron: '17 * * * *'", text)
        self.assertIn("workflow_dispatch:", text)
        self.assertIn("github.repository == 'FlyCatdev/dsh-Go-root'", text)
        self.assertIn("github.ref == 'refs/heads/main'", text)
        self.assertIn("persist-credentials: false", text)
        self.assertIn("python3 -I tooling/root_upstream_sync.py", text)
        self.assertNotIn("secrets.", text)
        self.assertNotIn("pull_request:", text)
        self.assertNotIn("pull-requests:", text)
        self.assertNotIn("RootApkCertificateVerifier.java", text)


if __name__ == "__main__":
    unittest.main()
