# Upstream sync for the personal Root fork

[中文](root-upstream-sync.md)

Only `FlyCatdev/dsh-Go-root` is supported; upstream is fixed to `ccch1mneyyy/dsh-Go` main. This neither opens an upstream PR nor changes the phone.

## Trigger and permissions

`Root upstream sync` checks this fork's default main at minute 17 every hour, or on manual dispatch. GitHub schedules can be delayed or disabled; this is not an exact-time service. Watch Actions status after prolonged public-repository inactivity.

The job uses only its temporary `GITHUB_TOKEN`, with `contents:write` and `actions:write`, without persisted credentials. It does not copy the phone's OAuth/PAT, receive signing secrets, or execute candidate scripts, tests, generators or builds. Candidate CI runs separately with read-only permissions.

## Sync sequence

1. Capture the trusted workflow checkout SHA, personal main SHA and upstream main SHA. If personal main has changed since the workflow started, stop and retry on the next check.
2. If upstream is already an ancestor of personal main, create no extra commit. Still reconcile its CI and publication runs, recovering an omitted CI or APK dispatch. Before considering newer upstream work, also recover a missing APK request for an already-green current main.
3. Otherwise merge the pinned upstream commit using Git in an owned disposable worktree only.
4. Explicitly retain this fork's `.github/workflows/`, Root release/certificate tooling and this sync tooling/documentation. These are fork-owned controls. Stop every other merge conflict: no blanket `--ours` and no removal of Root code to make checks pass.
5. Check source contracts for the Root backend, actual UID 0 guard, identity-scoped confirmation, Dart entry and focused tests. These are early refusal checks, not a replacement for actual CI.
6. Publish `automation/root-upstream-candidate-<short-personal-base>-<short-upstream>`. An existing ref must have the same full parents, sync message and protected content. Never force-push over it.
7. Explicitly dispatch candidate CI and verify this repository, the specific CI workflow, exact SHA, branch and event. On success compare personal main to the captured base again, then update main with the server enforcing a non-forced fast-forward. REST has no expected-old-SHA field; this is not permission to rewrite history.
8. Dispatch or reuse same-SHA main CI and wait for success, then reuse or explicitly dispatch a publishing (`publish:true`) APK run by its canonical actual-source-SHA title, not only an implicit `workflow_run` event. Pass the expected public source SHA; a main-ref race is rejected before compilation/signing. Build-only runs do not count as publishing runs. The APK workflow still owns isolated signing and publication; sync receives no signing material. A successful sync summary reporting queued/running APK status confirms coordination, not a completed public release.

GitHub suppresses ordinary push workflow runs caused by `GITHUB_TOKEN`, so explicit `workflow_dispatch` is required. Publication may accept only the designated CI workflow's successful same-SHA main `push` or `workflow_dispatch`, never an unrelated PR, branch or workflow's green result.

## Failures, recovery and versions

- Pre-promotion candidate failures, missing Root contracts, dependency/SDK incompatibility, permission failures or expiry stop without moving main. After promotion, failed main CI/APK stops publication and preserves the result. Never bypass checks or expand credentials. Candidate and CI records remain for inspection.
- Candidate CI, main CI and dispatch discovery share one deadline rather than restarting the budget at each stage. On expiry, the next check resumes from confirmed current-main state; sync does not stay alive waiting for APK compilation. Event and explicit publishing requests skip an already-published same source, while manual build-only mode remains available.
- Failed CI is not retried indefinitely. Inspect/fix it or manually rerun it on GitHub, then manually run sync again or wait for the next check. Matching queued/running/successful CI is reused instead of dispatched twice.
- If another job advances main after validation, do not overwrite it. The next check builds a candidate from the new main.
- Sync merges source only. It does not bump or normalize source versions or execute version/localization generators. Source keeps the upstream base version; personal Root artifact versions are computed by the build workflow. Version or other unexpected conflicts require manual resolution, never whole-file ours selection of pubspec that drops upstream dependencies.
- GitHub can reject reference pushes involving workflow changes. Stop on rejection; never copy an OAuth/PAT to work around it. Preserving fork workflow files is not a bypass of server permissions.
- A new manually dispatched workflow must first exist on default main. Inspect the summary, candidate provenance and exact CI records during initial integration and the first manual check.

## Own App update feed

A separate publication flow maintains the personal Root channel. Root prereleases are absent from `releases/latest`; changing only the repository name while keeping latest is insufficient. The Root channel must not fall back to differently signed official APKs. Select the greatest valid Root version rather than newest upload time, so older queued builds cannot regress the feed. APK package, hash and fixed personal certificate checks remain required. This sync helper performs no installation, uninstallation, migration or real-device Root validation.
