# Personal Root arm64 test APK

[中文](root-apk-release.md)

This applies only to personal prereleases in **FlyCatdev/dsh-Go-root**, not upstream production publishing. The workflow is `.github/workflows/android-root-apk.yml`, shown as **Android Root APK** in Actions.

## Package and safety boundaries

- Uses the standard `tooling/build-apk.sh --side --no-companion -f arm64` entry: release mode, arm64 only.
- Application ID: `io.github.ccch1mneyyy.dsh_app.test`; launcher label: **DSH Go 测试**. It installs alongside the original App with separate data, does not replace it, and does not automatically import its conversations or settings.
- Excludes the licensed companion pack. No upstream production key, Cloudflare/R2 credentials, beta token, or production distribution script is used.
- Optional Root requires explicit connection in settings and root-manager authorization. This separate package requires its own grant; authorization for the original App does not authorize this one.
- A successful build/CI run does not establish APatch, KernelSU, or Magisk device compatibility. Authorization, cancellation, stopping, and process cleanup still need device testing.

## Fixed personal signing identity (repository-owner setup)

Use the same personal signing key across versions. Store the private key and backups outside the repository; never commit it or paste it into issues, logs, or chat. Losing/changing the key normally prevents updating an existing test installation in place; uninstalling loses that test App's data. An already installed test App with the same package but a different signing key also cannot be updated in place: back up its data and let the user decide how to proceed. This workflow never uninstalls it automatically.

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
2. Source version must be `X.Y.Z-root.N+1`, for example `1.4.1-root.1+1`. Update the source version and bilingual guide READMEs, then run the real project generators; do not edit generated outputs. Increment `root.N` for each release rather than replacing an existing version.
3. In Actions choose **Android Root APK → Run workflow → main**. `publish` defaults to **false**, producing only a build artifact.

CLI equivalent:

```sh
gh workflow run android-root-apk.yml --ref main -f publish=false
```

The build uses the CI versions of Flutter 3.47.7, Node 24.22.1, JDK 17, and Gradle 9.3.1. It resolves locked Flutter dependencies, actually generates/checks localization and guides, and prepares the standard Gradle wrapper. It builds the full arm64 runtime with `runtime/build-runtime.sh arm64-v8a` and checks it with `tooling/check_runtime_bundle.py arm64`. The standard APK entry retains its JNI, tawcroot, and version checks; no empty runtime bypass is used.

GitHub runners set `UBUNTU_MIRROR`, `UBUNTU_ARCHIVE_AMD64`, and `UBUNTU_ARCHIVE_ARM64` to official Ubuntu origins to avoid timeouts to the default mirror. Fixed versions, SHA-256 checks, signed InRelease metadata, and deb hashes remain enforced. Without overrides local builds keep their original mirrors, and the bundled device-side source configuration is unchanged.

versionName comes from source without the `+1` placeholder; the standard build script generates versionCode from its build clock instead of fixing it at 1. Root workflow runs are serialized rather than publishing concurrently.

The **root-apk-arm64** artifact contains exactly:

- `dsh-go-X.Y.Z-root.N-arm64.apk`
- `SHA256SUMS`
- `build-metadata.json`: built SHA, package/version, ABI, APK hash, public certificate fingerprint, and the fact that device validation is still pending
- `signing-certificate.txt`: public fingerprint notice, not a private key

Before upload, checks require the `.test` package, test launcher label, source version, non-placeholder code, and arm64-only ABI. Google's `apksig` verification API from the same Android SDK checks the APK with minimum checked platform 21. Overall verification and v1/v2/v3 must succeed; the verifier must return exactly one current signer certificate DER. Its canonical SHA-256 must exactly match the repository variable, and Android Debug certificates are rejected. Certificate identity does not depend on CLI display labels or locale. Only the APK's public certificate is read, never the signing private key.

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

## Install and update

Download the Root APK from this fork's Releases, check `SHA256SUMS` and the personal certificate fingerprint, then manually install/update the test package. Future Root builds must keep the same package and personal signing identity to update the test App while preserving its data.

**The existing in-app updater still targets upstream.** It may download an upstream APK that installs as the original App rather than updating the Root test package. This change does not refactor update sources. Always update the Root test App manually from this fork's Releases; do not assume the upstream updater manages this personal branch.
