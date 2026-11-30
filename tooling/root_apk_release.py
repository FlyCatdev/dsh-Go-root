#!/usr/bin/env python3
"""Public-artifact checks for the personal Root original-package APK; never handles signing secrets."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

REPOSITORY = "FlyCatdev/dsh-Go-root"
PACKAGE = "io.github.ccch1mneyyy.dsh_app"
LABEL = "DSH Go"
BASE_VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
VERSION = re.compile(r"([0-9]+\.[0-9]+\.[0-9]+)-root\.([1-9][0-9]*)")
CI_PATH = ".github/workflows/ci.yml"
ROOT_WORKFLOW = ".github/workflows/android-root-apk.yml"
SHA = re.compile(r"[0-9a-f]{40}")
CERT = re.compile(r"[0-9a-fA-F]{64}")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def source_version(pubspec):
    match = re.search(r"^version:[ \t]*([^\s+]+)(?:\+[^\s]+)?[ \t]*$", Path(pubspec).read_text(), re.M)
    require(match is not None, "Source version is missing")
    root = VERSION.fullmatch(match[1])
    base = root[1] if root else match[1]
    require(BASE_VERSION.fullmatch(base) is not None, "Source version must be X.Y.Z (or a legacy Root version)")
    return base


def artifact_version(pubspec, sequence):
    require(re.fullmatch(r"[1-9][0-9]*", str(sequence)) is not None, "Root build sequence must be a positive integer")
    return source_version(pubspec) + "-root." + str(sequence)


def checked_version(pubspec, version, sequence):
    require(VERSION.fullmatch(version) is not None and version == artifact_version(pubspec, sequence),
            "Artifact version differs from source base or owning workflow sequence")
    return version


def context(repository, ref, sha):
    require(repository == REPOSITORY, "Only the personal Root fork may release this APK")
    require(ref == "refs/heads/main", "Only main may build or publish this APK")
    require(SHA.fullmatch(sha) is not None, "Expected the exact built Git commit")


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def run(args, timeout=120):
    return subprocess.run(args, check=True, capture_output=True, text=True, timeout=timeout).stdout


def badging(text, version):
    first = next((line for line in text.splitlines() if line.startswith("package:")), "")
    values = dict(re.findall(r"(\w+)='([^']*)'", first))
    require(values.get("name") == PACKAGE, "APK is not the required original-package application")
    require(values.get("versionName") == version, "APK version differs from source version")
    require(values.get("versionCode", "").isdigit(), "Missing APK versionCode")
    code = int(values["versionCode"])
    require(1 < code <= 2_100_000_000, "Invalid or placeholder APK versionCode")
    require("application-label:'" + LABEL + "'" in text.splitlines(), "Unexpected original-package launcher label")
    return code


def signer(record, expected):
    require(CERT.fullmatch(expected) is not None, "ROOT_ANDROID_CERT_SHA256 must be 64 hex digits without colons")
    keys = {"schema", "verified", "v1", "v2", "v3", "signer_count", "certificate_der_base64", "android_debug"}
    require(type(record) is dict and set(record) == keys and type(record["schema"]) is int and record["schema"] == 1,
            "Invalid canonical certificate verifier schema")
    require(all(type(record[key]) is bool for key in ["verified", "v1", "v2", "v3", "android_debug"]),
            "Canonical verifier flags must be booleans")
    require(record["verified"] and record["v1"] and record["v2"] and record["v3"],
            "APK must verify with v1, v2 and v3 signatures")
    require(type(record["signer_count"]) is int and record["signer_count"] == 1,
            "Expected exactly one current signer certificate")
    require(not record["android_debug"], "Android Debug certificate is forbidden")
    encoded = record["certificate_der_base64"]
    require(type(encoded) is str and encoded, "Missing current signer certificate DER")
    try:
        der = base64.b64decode(encoded, validate=True)
    except ValueError:
        raise ValueError("Invalid current signer certificate Base64") from None
    require(der and base64.b64encode(der).decode("ascii") == encoded, "Noncanonical or empty signer certificate encoding")
    actual = hashlib.sha256(der).hexdigest()
    require(actual == expected.lower(), "Signing certificate SHA-256 mismatch: expected_sha256=" + expected.lower() +
            "; observed_sha256=" + actual)
    return actual


def canonical_certificate(apksigner, apk):
    sdk_jar = Path(apksigner).resolve().parent / "lib/apksigner.jar"
    source = Path(__file__).with_name("RootApkCertificateVerifier.java")
    require(sdk_jar.is_file() and source.is_file(), "Canonical SDK certificate verifier inputs are missing")
    try:
        output = run(["java", "--class-path", str(sdk_jar), str(source), str(apk)])
        return json.loads(output)
    except (subprocess.SubprocessError, ValueError):
        # Never print DER, SDK stdout, certificate DN or exception details.
        raise ValueError("Canonical SDK certificate verification failed") from None


def stage(args):
    context(args.repository, args.ref, args.sha)
    version = checked_version(args.pubspec, args.version, args.sequence)
    require(run(["git", "rev-parse", "HEAD"]).strip() == args.sha, "Checkout is not the built SHA")
    code = badging(run([args.aapt2, "dump", "badging", args.apk]), version)
    cert = signer(canonical_certificate(args.apksigner, args.apk), args.cert)
    with zipfile.ZipFile(args.apk) as archive:
        names = archive.namelist()
        abis = {name.split("/")[1] for name in names if name.startswith("lib/") and len(name.split("/")) > 2}
        require(abis == {"arm64-v8a"}, "APK must contain only arm64 native libraries")
        require(not any(name.endswith("/companion/whale-girl.zip") for name in names), "Licensed companion pack must not be included")
    output = Path(args.output)
    output.mkdir(exist_ok=False)
    name = "dsh-go-" + version + "-arm64.apk"
    target = output / name
    shutil.copyfile(args.apk, target)
    metadata = {"repository": args.repository, "ref": args.ref, "source_sha": args.sha,
                "version": version, "tag": "v" + version, "version_code": code, "package": PACKAGE,
                "label": LABEL, "abi": "arm64-v8a", "apk": name, "sha256": digest(target),
                "bytes": target.stat().st_size, "certificate_sha256": cert, "signature_schemes": ["v1", "v2", "v3"],
                "side_build": False, "companion_pack": False, "device_root_validated": False,
                "workflow_run": os.environ.get("GITHUB_RUN_ID")}
    (output / "build-metadata.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n")
    (output / "SHA256SUMS").write_text(metadata["sha256"] + "  " + name + "\n")
    (output / "signing-certificate.txt").write_text("SHA-256: " + cert + "\nPersonal Root original-package certificate; different from the upstream release key.\n")
    print(json.dumps({"apk": name, "version": version, "version_code": code, "source_sha": args.sha}, ensure_ascii=False))


def trusted_ci(row, sha, workflow_id):
    return (row.get("head_sha") == sha and row.get("head_branch") == "main" and
            row.get("event") in {"push", "workflow_dispatch"} and row.get("workflow_id") == workflow_id and
            row.get("path") == CI_PATH and row.get("repository", {}).get("full_name") == REPOSITORY and
            row.get("head_repository", {}).get("full_name") == REPOSITORY)


def ci_run(runs, sha, workflow_id):
    matches = [row for row in runs if trusted_ci(row, sha, workflow_id)]
    require(matches, "No trusted main CI run exists for the exact built SHA; artifact retained, release blocked")
    return max(matches, key=lambda row: int(row["id"]))


def github(path):
    return json.loads(run(["gh", "api", "repos/" + REPOSITORY + "/" + path]))


def require_ci(sha):
    workflow = github("actions/workflows/ci.yml")
    require(workflow.get("path") == CI_PATH and type(workflow.get("id")) is int, "Expected the known CI workflow identity")
    rows = github("actions/workflows/" + str(workflow["id"]) + "/runs?branch=main&head_sha=" + sha + "&per_page=100")
    selected = ci_run(rows["workflow_runs"], sha, workflow["id"])
    if selected.get("status") != "completed":
        subprocess.run(["gh", "run", "watch", str(selected["id"]), "--repo", REPOSITORY,
                        "--exit-status", "--interval", "20"], check=True, timeout=2700)
    final = github("actions/runs/" + str(selected["id"]))
    require(trusted_ci(final, sha, workflow["id"]) and final.get("status") == "completed" and
            final.get("conclusion") == "success", "Exact-SHA trusted main CI did not succeed; release blocked")


def source_event(event, event_name, repository, ref, sha):
    context(repository, ref, sha)
    if event_name == "workflow_dispatch":
        expected = event.get("inputs", {}).get("expected_source_sha", "")
        require(type(expected) is str and (not expected or SHA.fullmatch(expected) and expected == sha),
                "Manual dispatch source SHA changed; build blocked before compilation or signing")
        publish = event.get("inputs", {}).get("publish", False)
        require(type(publish) is bool or publish in ("true", "false"), "Invalid manual publication input")
        return {"sha": sha, "automatic": False, "publish": publish is True or publish == "true"}
    require(event_name == "workflow_run", "Only manual or trusted CI completion may build Root APKs")
    row = event.get("workflow_run", {})
    workflow = github("actions/workflows/ci.yml")
    require(workflow.get("path") == CI_PATH and type(workflow.get("id")) is int, "Expected the known CI workflow identity")
    require(type(row.get("id")) is int, "Missing triggering CI run identity")
    actual = github("actions/runs/" + str(row["id"]))
    require(trusted_ci(row, sha, workflow["id"]) and trusted_ci(actual, sha, workflow["id"]) and
            actual.get("status") == row.get("status") == "completed" and
            actual.get("conclusion") == row.get("conclusion") == "success",
            "Trigger is not a successful trusted own-main CI run")
    return {"sha": sha, "automatic": True, "publish": True}


def already_published(sha, cert):
    # An optimization only: a missing/old match rebuilds safely under a new run number.
    releases = github("releases?per_page=100")
    for release in releases:
        tag = release.get("tag_name", "")
        if release.get("draft") or not release.get("published_at") or not VERSION.fullmatch(tag.removeprefix("v")):
            continue
        annotation_ref = lookup("repos/" + REPOSITORY + "/git/ref/tags/" + tag)
        if not annotation_ref or annotation_ref.get("object", {}).get("type") != "tag":
            continue
        annotation = github("git/tags/" + annotation_ref["object"]["sha"])
        message = annotation.get("message", "").rstrip("\n")
        prefix = "DSH Root APK workflow provenance\n"
        if not message.startswith(prefix):
            continue
        try:
            provenance = json.loads(message[len(prefix):])
        except ValueError:
            continue
        if (annotation.get("object", {}).get("sha") == sha and provenance.get("repository") == REPOSITORY and
                provenance.get("workflow") == ROOT_WORKFLOW and provenance.get("source_sha") == sha and
                provenance.get("certificate_sha256") == cert.lower()):
            return True
    return False


def prepare(args):
    require(CERT.fullmatch(args.cert) is not None, "Missing public certificate fingerprint")
    event = json.loads(Path(args.event_file).read_text())
    resolved = source_event(event, args.event_name, args.repository, args.ref, args.sha)
    require(run(["git", "rev-parse", "HEAD"]).strip() == resolved["sha"], "Checkout is not the triggering source SHA")
    version = artifact_version(args.pubspec, args.sequence)
    skip = resolved["publish"] and already_published(args.sha, args.cert)
    outputs = {"sha": args.sha, "version": version, "tag": "v" + version,
               "publish": str(resolved["publish"]).lower(), "skip": str(skip).lower()}
    with Path(os.environ["GITHUB_OUTPUT"]).open("a") as stream:
        for key, value in outputs.items():
            stream.write(key + "=" + value + "\n")
    print(json.dumps(outputs))


def lookup(path):
    result = subprocess.run(["gh", "api", path], capture_output=True, text=True, timeout=60)
    if result.returncode == 0:
        return json.loads(result.stdout)
    require("(HTTP 404)" in result.stderr, "Cannot safely determine whether GitHub object exists")
    return None


def owned_tag(prefix, tag, sha, message):
    ref = lookup(prefix + "/git/ref/tags/" + tag)
    if ref is not None:
        obj = ref.get("object", {})
        require(obj.get("type") == "tag" and SHA.fullmatch(obj.get("sha", "")), "Preexisting tag is not an owned annotated tag")
        annotation = json.loads(run(["gh", "api", prefix + "/git/tags/" + obj["sha"]]))
        require(annotation.get("tag") == tag and annotation.get("object", {}).get("type") == "commit" and
                annotation.get("object", {}).get("sha") == sha and annotation.get("message", "").rstrip("\n") == message,
                "Preexisting tag belongs to another run, commit, certificate or APK; never overwrite")
        return
    annotation = json.loads(run(["gh", "api", "--method", "POST", prefix + "/git/tags", "-f", "tag=" + tag,
                                 "-f", "message=" + message, "-f", "object=" + sha, "-f", "type=commit"]))
    require(SHA.fullmatch(annotation.get("sha", "")), "GitHub did not return the new annotated tag identity")
    # Atomic creation fails if a different ref appeared after lookup; never update/delete a ref.
    run(["gh", "api", "--method", "POST", prefix + "/git/refs", "-f", "ref=refs/tags/" + tag, "-f", "sha=" + annotation["sha"]])


def publish(args):
    context(args.repository, args.ref, args.sha)
    require(CERT.fullmatch(args.cert), "Missing public certificate fingerprint")
    run_id = os.environ.get("GITHUB_RUN_ID", "")
    require(run_id.isdigit(), "Publishing requires the owning GitHub workflow run ID")
    folder = Path(args.output)
    data = json.loads((folder / "build-metadata.json").read_text())
    version = data.get("version", "")
    require(VERSION.fullmatch(version), "Artifact version must be X.Y.Z-root.N")
    require(version == args.version, "Artifact and build-output versions differ")
    checked_version("app/pubspec.yaml", version, args.sequence)
    name = "dsh-go-" + version + "-arm64.apk"
    expected = {"repository": REPOSITORY, "ref": args.ref, "source_sha": args.sha, "package": PACKAGE,
                "tag": "v" + version, "apk": name, "label": LABEL, "abi": "arm64-v8a", "side_build": False,
                "companion_pack": False, "device_root_validated": False, "signature_schemes": ["v1", "v2", "v3"],
                "certificate_sha256": args.cert.lower(), "workflow_run": run_id}
    require(data.get("side_build") is False and all(data.get(key) == value for key, value in expected.items()),
            "Artifact identity or certificate metadata mismatch")
    assets = [name, "SHA256SUMS", "build-metadata.json", "signing-certificate.txt"]
    require({path.name for path in folder.iterdir()} == set(assets), "Unexpected or missing artifact files")
    require(all((folder / item).is_file() and not (folder / item).is_symlink() for item in assets), "Artifact files must be regular files")
    require(digest(folder / name) == data["sha256"] and (folder / name).stat().st_size == data["bytes"], "Artifact APK hash/size mismatch")
    require((folder / "SHA256SUMS").read_text() == data["sha256"] + "  " + name + "\n", "Checksum manifest mismatch")
    require_ci(args.sha)
    tag = "v" + version
    prefix = "repos/" + REPOSITORY
    require(lookup(prefix + "/releases/tags/" + tag) is None, "A release already exists; inspect it rather than overwrite")
    message = "DSH Root APK workflow provenance\n" + json.dumps({
        "repository": REPOSITORY, "workflow": ROOT_WORKFLOW, "run_id": run_id,
        "source_sha": args.sha, "certificate_sha256": args.cert.lower(),
    }, sort_keys=True, separators=(",", ":"))
    owned_tag(prefix, tag, args.sha, message)
    notes = ("个人 Root 原包名预发布版 / Personal Root original-package prerelease\n\n"
             "Original package: `" + PACKAGE + "` (DSH Go). It has the same application ID as the official App, "
             "but a different personal signing key: it cannot coexist with or update the official installation in place.\n\n"
             "This task only builds/publishes an APK. No phone installation, uninstallation or migration is performed. "
             "Before considering ANY uninstall, securely back up outside this App and verify recovery of conversations, local data, "
             "configuration and signing keys in the current DSH environment. Do not bypass signature verification.\n\n"
             "Future original-package Root versions use this same personal key. The root.1 side package (.test), "
             "if installed, remains separate and is not updated by this APK. "
             "Root authorization and cleanup still require real-device validation. "
             "No licensed companion pack or production/beta publishing credentials are included.\n\n"
             "Manual updates: use this fork's Releases. The updater still points upstream; an official "
             "different-signature APK cannot update this personal build.\n\n"
             "Built commit: `" + args.sha + "`\nCertificate SHA-256: `" + args.cert.lower() + "`\n")
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", prefix="root-release-notes-", suffix=".md",
                                     dir=os.environ.get("RUNNER_TEMP"), delete=False) as stream:
        stream.write(notes)
        notes_file = stream.name
    # With all assets supplied, gh creates a draft, uploads, then publishes; on failure it
    # attempts draft cleanup. Keep this transaction rather than creating a public shell release.
    subprocess.run(["gh", "release", "create", tag, "--repo", REPOSITORY, "--verify-tag", "--target", args.sha,
                    "--prerelease", "--latest=false", "--title", "DSH Go Root " + version, "--notes-file", notes_file] +
                   [str(folder / item) for item in assets], check=True, timeout=600)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    version = commands.add_parser("version")
    version.add_argument("--pubspec", default="app/pubspec.yaml")
    version.add_argument("--sequence", required=True)
    preparation = commands.add_parser("prepare")
    preparation.add_argument("--repository", required=True)
    preparation.add_argument("--ref", required=True)
    preparation.add_argument("--sha", required=True)
    preparation.add_argument("--cert", required=True)
    preparation.add_argument("--event-file", required=True)
    preparation.add_argument("--event-name", required=True)
    preparation.add_argument("--pubspec", default="app/pubspec.yaml")
    preparation.add_argument("--sequence", required=True)
    for name in ["stage", "publish"]:
        command = commands.add_parser(name)
        command.add_argument("--repository", required=True)
        command.add_argument("--ref", required=True)
        command.add_argument("--sha", required=True)
        command.add_argument("--cert", required=True)
        command.add_argument("--version", required=True)
        command.add_argument("--sequence", required=True)
        command.add_argument("--output", default="dist-root-apk")
        if name == "stage":
            command.add_argument("--apk", required=True)
            command.add_argument("--aapt2", required=True)
            command.add_argument("--apksigner", required=True)
            command.add_argument("--pubspec", default="app/pubspec.yaml")
    args = parser.parse_args()
    try:
        if args.action == "version": print(artifact_version(args.pubspec, args.sequence))
        elif args.action == "prepare": prepare(args)
        elif args.action == "stage": stage(args)
        else: publish(args)
    except (ValueError, OSError, subprocess.SubprocessError, zipfile.BadZipFile) as error:
        # Do not echo command output; verifier failures must never expose signing inputs.
        print("root-apk-release: " + (str(error) if isinstance(error, ValueError) else type(error).__name__), file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
