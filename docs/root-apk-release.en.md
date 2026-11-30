# Personal Root arm64 original-package APK

[中文](root-apk-release.md)

This applies only to personal prereleases in **FlyCatdev/dsh-Go-root**, not upstream production publishing. The workflow is `.github/workflows/android-root-apk.yml`, shown as **Android Root APK** in Actions.

## Package and safety boundaries

- Uses the standard `tooling/build-apk.sh --no-companion --no-star -f arm64` entry: release mode, arm64 only.
- Starting with `1.4.1-root.2`, application ID is the original `io.github.ccch1mneyyy.dsh_app`, launcher label **DSH Go**, without `--side`. It cannot coexist with the official App because the appId is identical. Its personal signing identity is different, so it cannot update the official installation in place. Same appId does not mean same signing key.
- Excludes the licensed companion pack. No upstream production key, Cloudflare/R2 credentials, beta token, or production distribution script is used.
- This task only builds, verifies, and publishes an APK: **the phone is left untouched**. The workflow never installs, uninstalls, clears data, or migrates anything. For any future installation the user must check root-manager authorization; optional Root still requires explicit connection in settings.
- A successful build/CI run does not establish APatch, KernelSU, or Magisk device compatibility. Authorization, cancellation, stopping, and process cleanup still need device testing.

## Fixed personal signing identity (repository-owner setup)

Keep the same fixed personal signing key across our original-package Root versions. It is not the official production key/certificate; this change neither replaces the key/pin nor bypasses signature checks. Keep private keys/backups outside the repository and out of issues, logs, or chat.

**Complete a secure external backup and verify the recovery plan BEFORE ANY uninstall.** Keep backups outside the current App's private storage, not merely outside the Git repository. The current development DSH environment contains signing keys, local data, conversations, workspaces, and access configuration; uninstalling/clearing data may delete them together. Do not uninstall the original App until those contents are recoverable. Installation, uninstallation, and migration are outside this task and require a separate explicit decision.

Configure these under **Settings → Secrets and variables → Actions**:

| Type | Name | Value |
|---|---|---|
| Secret | `ROOT_ANDROID_KEYSTORE_BASE64` | Base64 text of the fixed personal keystore |
| Secret | `ROOT_ANDROID_STORE_PASSWORD` | Keystore password |
| Secret | `ROOT_ANDROID_KEY_ALIAS` | Personal signing entry alias |
| Secret | `ROOT_ANDROID_KEY_PASSWORD` | Entry password |
| Variable | `ROOT_ANDROID_CERT_SHA256` | Public certificate SHA-256: 64 hexadecimal digits, no colons |

These are not upstream signing credentials. The workflow checks that settings exist without displaying values. It decodes the keystore in runner temporary storage, generates access-restricted properties at an ignored path, and cleans only files owned by this run. Only verified runtime download inputs are cached; Gradle caching is disabled, and private signing inputs are never uploaded.

## Build

1. Merge reviewed Root code and build configuration into your own `main`, allowing normal **CI** to run for that main push.
2. Source `pubspec`, AppInfo fallback and guide versions follow the upstream base (for example `1.4.2+1`), rather than changing source versions on every automatic build. CI allocates artifact version `X.Y.Z-root.N` and passes the standard script's `--build-name` override. A new release of the same base must have a larger `root.N`; never overwrite a tag/asset. Root builds also pass `--dart-define=DSH_ROOT_UPDATE_CHANNEL=true`.
3. In Actions choose **Android Root APK → Run workflow → main**. `publish` defaults to **false**, producing only a build artifact.

CLI equivalent:

```sh
gh workflow run android-root-apk.yml --ref main -f publish=false
```

The build uses the CI versions of Flutter 3.47.7, Node 24.22.1, JDK 17, and Gradle 9.3.1. It resolves locked Flutter dependencies, actually generates/checks localization and guides, and prepares the standard Gradle wrapper. It builds the full arm64 runtime with `runtime/build-runtime.sh arm64-v8a` and checks it with `tooling/check_runtime_bundle.py arm64`. The standard APK entry retains its JNI, tawcroot, and version checks; no empty runtime bypass is used.

GitHub runners set `UBUNTU_MIRROR`, `UBUNTU_ARCHIVE_AMD64`, and `UBUNTU_ARCHIVE_ARM64` to official Ubuntu origins to avoid timeouts to the default mirror. Fixed versions, SHA-256 checks, signed InRelease metadata, and deb hashes remain enforced. Without overrides local builds keep their original mirrors, and the bundled device-side source configuration is unchanged.

versionName is the CI-allocated base version plus `-root.N`, without `+1`; the standard build script still generates versionCode from its build clock instead of fixing it at 1. Root workflow runs are serialized rather than publishing concurrently.

The **root-apk-arm64** artifact contains exactly:

- `dsh-go-X.Y.Z-root.N-arm64.apk`
- `SHA256SUMS`
- `build-metadata.json`: built SHA, package/version, ABI, APK hash, public certificate fingerprint, and the fact that device validation is still pending
- `signing-certificate.txt`: public fingerprint notice, not a private key

Before upload, checks require the original `io.github.ccch1mneyyy.dsh_app` package, **DSH Go** launcher label, `side_build=false`, expected artifact version, non-placeholder code, and arm64-only ABI. Google's `apksig` verification API from the same Android SDK checks the APK with minimum checked platform 21. Overall verification and v1/v2/v3 must succeed; the verifier must return exactly one current signer certificate DER. Its canonical SHA-256 must exactly match the repository variable, and Android Debug certificates are rejected. Certificate identity does not depend on CLI display labels or locale. Only the APK's public certificate is read, never the signing private key.

## Publish (explicitly optional)

Only an explicit `publish=true` enters the separate publishing job:

```sh
gh workflow run android-root-apk.yml --ref main -f publish=true
```

- It still performs a new signed build and verification; it never silently reuses a different run's or commit's APK.
- The publishing job receives no signing secrets. It uses only this repository's `GITHUB_TOKEN`, with `contents:write` and `actions:read`.
- It requires a successful **main-push CI** run for the exact built SHA. An in-progress run is watched with a deadline. Missing, failing, cancelled, or timed-out CI blocks publication while retaining the build artifact.
- The Release must be absent. A missing tag is atomically created as an annotated `vX.Y.Z-root.N` with intrinsic repository, workflow run ID, exact built SHA, and personal-certificate provenance, not whatever main points to later. The same run/source SHA/certificate may reuse its owned orphan tag after failure; lightweight, foreign, or mismatching tags are rejected without updating a ref.
- It creates only this fork's **prerelease**, explicitly not latest. It never overwrites a tag, Release, or existing asset.
- All four assets are supplied together to `gh release create`, whose transaction creates a draft, uploads assets, and only then publishes the prerelease; it attempts draft cleanup on failure instead of exposing an empty release first. An owned annotated tag may remain. If the Release is still absent, a retry of the same workflow run can safely reuse that tag. An existing Release or leftover draft stops for explicit inspection; unknown objects are never overwritten or deleted. An already published version still requires a new source version.

Public artifact validation and release gating are in `tooling/root_apk_release.py`. Local tests use fake public data without reading private keys or invoking live publishing APIs:

```sh
python3 -m unittest discover -s tooling -p 'test_root_apk_release.py'
```

## Own Root update channel

Root builds enable `--dart-define=DSH_ROOT_UPDATE_CHANNEL=true` and use only the GitHub Releases list API for `FlyCatdev/dsh-Go-root`, including prereleases. AppVersion numeric ordering selects a usable published `root.N` arm64 asset rather than trusting API order. Drafts, malformed entries, non-Root versions and incomplete assets are ignored. Non-Root builds retain upstream behavior by default.

This channel ignores original mirrors, feeds, accelerators and beta settings. It does not use `/releases/latest` or `latest/download/update.json`, and sends no GitHub/beta token in update requests. Size/digest come from API asset metadata; if a digest is absent, only the same fork/tag's `SHA256SUMS` may supply it. No valid digest means no download. Existing hash, version/package and installed-signature guards remain intact. Stale upstream cached offers are discarded without clearing conversations, keys or other user data.

**One manual bootstrap update is still required.** Installed `root.2` contains the old update configuration; changing GitHub publishing cannot rewrite a compiled installed APK. Manually obtain the first new-channel APK from this fork's Releases, verify the personal certificate and install it as a normal same-signature update. Only then can in-app checks discover future own-fork Root releases. For an existing personal original-package installation, this is not an uninstall/migration procedure.

## Install and update

This task only produces the original-package APK; **it does not replace the official installation on the phone**. If installation is considered later, verify `SHA256SUMS` and the fixed personal certificate first. The different signature prevents an in-place update of the official App: complete the backup/recovery checks above before separately deciding any phone-side steps. Never bypass Android signature verification.

Future original-package Root versions retain the same appId and fixed personal key, allowing updates of our own original-package installation, not an official-key installation. The published `v1.4.1-root.1` coexistence APK is not overwritten: it uses `.test`; if installed it remains a separate App, is not updated by this APK, and has no automatic data migration.

After bootstrap, in-app checks use this fork; manual downloads from its Releases remain available. Old `root.2` still targets upstream until that bootstrap update. An official differently signed APK cannot update this personal build; every route must retain the same trusted signing identity, never bypass signatures.
