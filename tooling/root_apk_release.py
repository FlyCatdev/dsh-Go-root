#!/usr/bin/env python3
"""Public-artifact checks for the personal Root side APK; never handles signing secrets."""
import argparse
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
PACKAGE = "io.github.ccch1mneyyy.dsh_app.test"
LABEL = "DSH Go 测试"
VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+-root\.[1-9][0-9]*")
SHA = re.compile(r"[0-9a-f]{40}")
CERT = re.compile(r"[0-9a-fA-F]{64}")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def source_version(pubspec):
    match = re.search(r"^version:\s*([^\s+]+)(?:\+[^\s]+)?\s*$", Path(pubspec).read_text(), re.M)
    require(match is not None and VERSION.fullmatch(match[1]), "Source version must be X.Y.Z-root.N")
    return match[1]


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
    require(values.get("name") == PACKAGE, "APK is not the separate .test application")
    require(values.get("versionName") == version, "APK version differs from source version")
    require(values.get("versionCode", "").isdigit(), "Missing APK versionCode")
    code = int(values["versionCode"])
    require(1 < code <= 2_100_000_000, "Invalid or placeholder APK versionCode")
    require("application-label:'" + LABEL + "'" in text.splitlines(), "Unexpected side-build launcher label")
    return code


def excluded_certificate_context(line):
    # SDK spelling may use spaces, hyphens, underscores or camelCase. These roles
    # are never the current signer certificate, even if their field includes a pin.
    normalized = re.sub(r"[^a-z]", "", line.lower())
    return bool(re.search(r"\bDN\b", line, re.I)) or any(
        role in normalized for role in ("publickey", "sourcestamp", "distinguishedname", "certificatedn", "subject", "issuer", "lineage"))


def public_signer_diagnostics(text):
    # These are diagnostic candidates only, never accepted signer identities. Do not echo
    # certificate DN/subject/issuer, arbitrary SDK text, or anything except public digests.
    candidates = []
    for number, line in enumerate(text.splitlines(), 1):
        if not re.search(r"certificate.*SHA[- ]?256", line, re.I):
            continue
        if excluded_certificate_context(line):
            continue
        hashes = re.findall(r"(?<![0-9a-fA-F])(?:[0-9a-fA-F]{64}|(?:[0-9a-fA-F]{2}:){31}[0-9a-fA-F]{2})(?![0-9a-fA-F])", line)
        for value in hashes[:1]:
            candidates.append({"line": number, "sha256": value.replace(":", "").lower(),
                               "digest_label": bool(re.search(r"\bdigest\b", line, re.I)),
                               "fingerprint_label": bool(re.search(r"\bfingerprint\b", line, re.I)),
                               "indented": bool(line[:1].isspace())})
        if len(candidates) == 4:
            break
    counts = re.findall(r"^\s*Number of signers:\s*([0-9]{1,6})\s*$", text, re.M | re.I)[:4]
    return {"certificate_candidates": candidates, "number_of_signers": counts}


def signer(text, expected):
    require(CERT.fullmatch(expected) is not None, "ROOT_ANDROID_CERT_SHA256 must be 64 hex digits without colons")
    for scheme in ("v1", "v2", "v3"):
        require(re.search(r"^Verified using " + scheme + r" scheme[^\n]*:\s*true\s*$", text, re.M),
                "APK must verify with v1, v2 and v3 signatures")
    require(not re.search(r"CN\s*=\s*\"?Android Debug\"?(?:\s*[,\n]|\s*$)", text, re.I), "Android Debug certificate is forbidden")
    expected = expected.lower()
    announced = re.findall(r"^[ \t]*Number of signers:[ \t]*([0-9]{1,6})[ \t]*$", text, re.M | re.I)
    require(announced == ["1"], "Expected exactly one declared APK signer: declarations=" + json.dumps(announced[:4]))
    field = re.compile(r"certificate[ \t]+SHA[- ]?256[ \t]+digest:[ \t]*", re.I)
    # Count actual digest-field lines before validating their labels: an injected accepted
    # label cannot conceal a second real certificate with a different/unrecognized label.
    fields = [(line, found.end()) for line in text.splitlines()
              if not excluded_certificate_context(line)
              for found in field.finditer(line)]
    displayed = [line[end:].strip().replace(":", "").lower() for line, end in fields[:4]]
    public = [value if CERT.fullmatch(value) else "<invalid digest length " + str(len(value)) + ">" for value in displayed]
    detail = "parsed_count=" + str(len(fields)) + "; expected_sha256=" + expected + "; observed_sha256=" + json.dumps(public)
    require(fields, "Missing signer certificate SHA-256 line: " + detail + "; public_diagnostics=" +
            json.dumps(public_signer_diagnostics(text), sort_keys=True))
    require(len(fields) == 1, "Multiple signer certificate SHA-256 lines: " + detail)
    # Support the legacy index and bounded parenthesized SDK-range labels, in either
    # order. Diagnostic candidates and arbitrary subject text never become identities.
    match = re.fullmatch(r"[ \t]*Signer(?P<label>(?:[ \t]+(?:#[0-9]+|\([A-Za-z0-9_=, .:+/-]{1,160}\))){0,2})"
                         r"[ \t]+certificate[ \t]+SHA-256[ \t]+digest:[ \t]*(?P<digest>[^ \t\r\n]*)[ \t]*",
                         fields[0][0], re.I | re.ASCII)
    require(match is not None, "Unsupported signer certificate SHA-256 label: " + detail)
    label = match["label"]
    require(re.findall(r"#([0-9]+)", label) in ([], ["1"]) and label.count("(") <= 1,
            "Ambiguous signer certificate SHA-256 label: " + detail)
    actual = match["digest"]
    require(re.fullmatch(r"(?:[0-9a-fA-F]{64}|(?:[0-9a-fA-F]{2}:){31}[0-9a-fA-F]{2})", actual),
            "Malformed signer certificate SHA-256 digest: " + detail)
    require(actual.replace(":", "").lower() == expected, "Signing certificate SHA-256 mismatch: " + detail)
    return expected


def stage(args):
    context(args.repository, args.ref, args.sha)
    version = source_version(args.pubspec)
    require(run(["git", "rev-parse", "HEAD"]).strip() == args.sha, "Checkout is not the built SHA")
    code = badging(run([args.aapt2, "dump", "badging", args.apk]), version)
    cert = signer(run([args.apksigner, "verify", "-v", "--min-sdk-version", "21", "--print-certs", args.apk]), args.cert)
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
                "side_build": True, "companion_pack": False, "device_root_validated": False,
                "workflow_run": os.environ.get("GITHUB_RUN_ID")}
    (output / "build-metadata.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n")
    (output / "SHA256SUMS").write_text(metadata["sha256"] + "  " + name + "\n")
    (output / "signing-certificate.txt").write_text("SHA-256: " + cert + "\nPersonal Root side-build certificate; not the upstream release key.\n")
    print(json.dumps({"apk": name, "version": version, "version_code": code, "source_sha": args.sha}, ensure_ascii=False))


def ci_run(runs, sha):
    matches = [row for row in runs if row.get("headSha") == sha and row.get("event") == "push" and row.get("headBranch") == "main"]
    require(matches, "No main-push CI run exists for the exact built SHA; artifact retained, release blocked")
    return max(matches, key=lambda row: int(row["databaseId"]))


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
    require(version == args.version == source_version("app/pubspec.yaml"), "Artifact, source and build-output versions differ")
    name = "dsh-go-" + version + "-arm64.apk"
    expected = {"repository": REPOSITORY, "ref": args.ref, "source_sha": args.sha, "package": PACKAGE,
                "tag": "v" + version, "apk": name, "label": LABEL, "abi": "arm64-v8a", "side_build": True,
                "companion_pack": False, "device_root_validated": False, "signature_schemes": ["v1", "v2", "v3"],
                "certificate_sha256": args.cert.lower(), "workflow_run": run_id}
    require(all(data.get(key) == value for key, value in expected.items()), "Artifact identity or certificate metadata mismatch")
    assets = [name, "SHA256SUMS", "build-metadata.json", "signing-certificate.txt"]
    require({path.name for path in folder.iterdir()} == set(assets), "Unexpected or missing artifact files")
    require(all((folder / item).is_file() and not (folder / item).is_symlink() for item in assets), "Artifact files must be regular files")
    require(digest(folder / name) == data["sha256"] and (folder / name).stat().st_size == data["bytes"], "Artifact APK hash/size mismatch")
    require((folder / "SHA256SUMS").read_text() == data["sha256"] + "  " + name + "\n", "Checksum manifest mismatch")
    runs = json.loads(run(["gh", "run", "list", "--repo", REPOSITORY, "--workflow", "ci.yml", "--event", "push", "--branch", "main",
                           "--commit", args.sha, "--limit", "20", "--json", "databaseId,headSha,status,conclusion,event,headBranch"]))
    selected = ci_run(runs, args.sha)
    if selected["status"] != "completed":
        subprocess.run(["gh", "run", "watch", str(selected["databaseId"]), "--repo", REPOSITORY, "--exit-status", "--interval", "20"], check=True, timeout=2700)
    final = json.loads(run(["gh", "run", "view", str(selected["databaseId"]), "--repo", REPOSITORY,
                            "--json", "headSha,status,conclusion,event,headBranch"]))
    require(final.get("headSha") == args.sha and final.get("event") == "push" and final.get("headBranch") == "main" and
            final.get("status") == "completed" and final.get("conclusion") == "success", "Exact-SHA main CI did not succeed; release blocked")
    tag = "v" + version
    prefix = "repos/" + REPOSITORY
    require(lookup(prefix + "/releases/tags/" + tag) is None, "A release already exists; inspect it rather than overwrite")
    message = "DSH Root APK workflow provenance\n" + json.dumps({
        "repository": REPOSITORY, "workflow": ".github/workflows/android-root-apk.yml", "run_id": run_id,
        "source_sha": args.sha, "certificate_sha256": args.cert.lower(),
    }, sort_keys=True, separators=(",", ":"))
    owned_tag(prefix, tag, args.sha, message)
    notes = ("个人 Root 测试版 / Personal Root prerelease\n\n"
             "Side package: `" + PACKAGE + "` (DSH Go 测试), separate data; does not replace the original App.\n\n"
             "APK was signed with this fork's fixed personal key, not the upstream key. "
             "Root authorization and cleanup still require real-device validation. "
             "No licensed companion pack or production/beta publishing credentials are included.\n\n"
             "Manual updates: download future Root APKs from this fork's Releases. The in-app updater still points upstream.\n\n"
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
    for name in ["stage", "publish"]:
        command = commands.add_parser(name)
        command.add_argument("--repository", required=True)
        command.add_argument("--ref", required=True)
        command.add_argument("--sha", required=True)
        command.add_argument("--cert", required=True)
        command.add_argument("--output", default="dist-root-apk")
        if name == "stage":
            command.add_argument("--apk", required=True)
            command.add_argument("--aapt2", required=True)
            command.add_argument("--apksigner", required=True)
            command.add_argument("--pubspec", default="app/pubspec.yaml")
        else:
            command.add_argument("--version", required=True)
    args = parser.parse_args()
    try:
        if args.action == "version": print(source_version(args.pubspec))
        elif args.action == "stage": stage(args)
        else: publish(args)
    except (ValueError, OSError, subprocess.SubprocessError, zipfile.BadZipFile) as error:
        # Do not echo command output; verifier failures must never expose signing inputs.
        print("root-apk-release: " + (str(error) if isinstance(error, ValueError) else type(error).__name__), file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
