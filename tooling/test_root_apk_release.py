import argparse
import contextlib
import hashlib
import io
import importlib.util
import json
import os
import textwrap
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

MODULE = Path(__file__).with_name("root_apk_release.py")
spec = importlib.util.spec_from_file_location("root_apk_release", MODULE)
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


class RootApkReleaseTest(unittest.TestCase):
    sha = "a" * 40
    cert = "b" * 64
    version = "1.4.1-root.1"

    def setUp(self):
        self.environment = patch.dict(release.os.environ, {"GITHUB_RUN_ID": "42"})
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def test_github_ubuntu_origins_override_without_changing_default_pins(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / "runtime/build-runtime.sh").read_text()
        defaults = {
            "UBUNTU_MIRROR": "https://mirrors.tuna.tsinghua.edu.cn/ubuntu-cdimage/ubuntu-base/releases/24.04/release",
            "UBUNTU_ARCHIVE_AMD64": "https://mirrors.tuna.tsinghua.edu.cn/ubuntu",
            "UBUNTU_ARCHIVE_ARM64": "https://mirrors.tuna.tsinghua.edu.cn/ubuntu-ports",
        }
        official = {
            "UBUNTU_MIRROR": "https://cdimage.ubuntu.com/ubuntu-base/releases/24.04/release",
            "UBUNTU_ARCHIVE_AMD64": "https://archive.ubuntu.com/ubuntu",
            "UBUNTU_ARCHIVE_ARM64": "https://ports.ubuntu.com/ubuntu-ports",
        }
        assignments = []
        for name in defaults:
            lines = [line for line in source.splitlines() if line.startswith(name + "=")]
            self.assertEqual(1, len(lines))
            assignments.extend(lines)
        command = "\n".join(assignments) + '\nprintf "%s\\n" "$UBUNTU_MIRROR" "$UBUNTU_ARCHIVE_AMD64" "$UBUNTU_ARCHIVE_ARM64"'
        for environment, expected in [({}, defaults), (official, official)]:
            result = subprocess.run(["bash", "-c", command], env=environment, capture_output=True, text=True, check=True)
            self.assertEqual(list(expected.values()), result.stdout.splitlines())
        self.assertIn("[ubuntu-base-24.04.5-base-arm64.tar.gz]=a91d5a93010193712d346d761372b7c9db6dfcf093893161c64ca107f05914f2", source)
        workflow = (root / ".github/workflows/android-root-apk.yml").read_text()
        for name, value in official.items():
            self.assertIn(name + ": " + value, workflow)

    def test_only_personal_root_versions_are_accepted(self):
        with tempfile.TemporaryDirectory() as directory:
            pubspec = Path(directory) / "pubspec.yaml"
            for version in [self.version, "2.0.0-root.23"]:
                pubspec.write_text("version: " + version + "+1\n")
                self.assertEqual(version, release.source_version(pubspec))
            for version in ["1.4.1", "1.4.1-beta.1", "1.4.1-root.0", "1.4.1-root.1;echo"]:
                pubspec.write_text("version: " + version + "+1\n")
                with self.assertRaises(ValueError): release.source_version(pubspec)

    def test_repository_ref_and_exact_sha_are_required(self):
        release.context(release.REPOSITORY, "refs/heads/main", self.sha)
        for repository, ref, sha in [("ccch1mneyyy/dsh-Go", "refs/heads/main", self.sha),
                                     (release.REPOSITORY, "refs/heads/feature", self.sha),
                                     (release.REPOSITORY, "refs/heads/main", "main")]:
            with self.assertRaises(ValueError): release.context(repository, ref, sha)

    def badge(self, package=release.PACKAGE, version=None, code="11281930", label=release.LABEL):
        return ("package: name='" + package + "' versionCode='" + code + "' versionName='" + (version or self.version) + "'\n"
                "application-label:'" + label + "'\n")

    def test_side_package_label_and_real_version_code(self):
        self.assertEqual(11281930, release.badging(self.badge(), self.version))
        for text in [self.badge(package="io.github.ccch1mneyyy.dsh_app"), self.badge(code="1"),
                     self.badge(version="1.4.1"), self.badge(label="DSH Go")]:
            with self.assertRaises(ValueError): release.badging(text, self.version)

    def signature(self, cert=None, dn="CN=Personal Root"):
        return "\n".join(["Verified using " + v + " scheme (test): true" for v in ["v1", "v2", "v3"]]) + \
            "\nNumber of signers: 1\nSigner #1 certificate DN: " + dn + "\nSigner #1 certificate SHA-256 digest: " + (cert or self.cert) + "\n"

    def test_signatures_require_all_schemes_and_pinned_non_debug_certificate(self):
        self.assertEqual(self.cert, release.signer(self.signature(), self.cert))
        for text in [self.signature().replace("v1 scheme (test): true", "v1 scheme (test): false"),
                     self.signature(cert="c" * 64), self.signature(dn="CN=Android Debug, O=Android"),
                     self.signature(dn='CN="Android Debug", O=Android'),
                     self.signature() + "Signer #2 certificate SHA-256 digest: " + self.cert + "\n"]:
            with self.assertRaises(ValueError): release.signer(text, self.cert)
        with self.assertRaises(ValueError): release.signer(self.signature(), "bb:bb")

    def test_workflow_prechecks_only_public_der_before_gradle_properties(self):
        workflow = Path(__file__).resolve().parents[1] / ".github/workflows/android-root-apk.yml"
        step = workflow.read_text().split("      - name: Prepare private personal signing inputs\n", 1)[1].split("      - name: Build signed separate arm64 Root APK", 1)[0]
        self.assertIn("ROOT_ANDROID_CERT_SHA256: ${{ vars.ROOT_ANDROID_CERT_SHA256 }}", step)
        self.assertLess(step.index("if certificate != expected:"), step.index("with properties.open"))
        code = textwrap.dedent("          exported = subprocess.run" + step.split("          exported = subprocess.run", 1)[1].split("          def escape(value):", 1)[0])
        public_der = b"synthetic public certificate DER bytes; never a private key"
        fingerprint = hashlib.sha256(public_der).hexdigest()
        for expected in [fingerprint, "0" * 64]:
            captured = io.StringIO()
            with patch.dict(os.environ, {"ROOT_ANDROID_KEY_ALIAS": "synthetic-alias", "ROOT_ANDROID_STORE_PASSWORD": "SYNTHETIC_PASSWORD_NOT_FOR_ARGV", "ROOT_ANDROID_CERT_SHA256": expected.upper()}), patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, public_der, b"UNSAFE_GENERAL_OUTPUT")) as keytool, contextlib.redirect_stdout(captured):
                scope = {"subprocess": subprocess, "hashlib": hashlib, "os": os, "key": Path("/synthetic/not-read.jks")}
                if expected == fingerprint:
                    exec(compile(code, str(workflow), "exec"), scope)
                else:
                    with self.assertRaisesRegex(SystemExit, "public certificate differs"):
                        exec(compile(code, str(workflow), "exec"), scope)
                argv = keytool.call_args.args[0]
                self.assertEqual(["keytool", "-exportcert"], argv[:2])
                self.assertIn("-storepass:env", argv)
                self.assertNotIn("SYNTHETIC_PASSWORD_NOT_FOR_ARGV", argv)
                self.assertNotIn("-rfc", argv)
                self.assertTrue(keytool.call_args.kwargs["capture_output"])
                self.assertTrue(keytool.call_args.kwargs["check"])
                self.assertLessEqual(keytool.call_args.kwargs["timeout"], 60)
            self.assertIn(fingerprint, captured.getvalue())
            self.assertNotIn("synthetic public certificate DER bytes", captured.getvalue())
            self.assertNotIn("UNSAFE_GENERAL_OUTPUT", captured.getvalue())
            self.assertNotIn("SYNTHETIC_PASSWORD_NOT_FOR_ARGV", captured.getvalue())

    def test_signer_diagnostics_distinguish_missing_multiple_and_wrong_hash(self):
        changed = self.signature().replace("certificate SHA-256 digest:", "certificate SHA-256 fingerprint:")
        with self.assertRaisesRegex(ValueError, "Missing signer.*parsed_count=0") as missing:
            release.signer(changed, self.cert)
        self.assertIn(self.cert, str(missing.exception))
        self.assertIn('"fingerprint_label": true', str(missing.exception))
        self.assertIn('"number_of_signers": ["1"]', str(missing.exception))
        multiple = self.signature() + "Signer #2 certificate SHA-256 digest: " + "c" * 64 + "\n"
        with self.assertRaisesRegex(ValueError, "Multiple signer.*parsed_count=2") as repeated:
            release.signer(multiple, self.cert)
        self.assertIn("c" * 64, str(repeated.exception))
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch: parsed_count=1") as different:
            release.signer(self.signature(cert="c" * 64), self.cert)
        self.assertIn("expected_sha256=" + self.cert, str(different.exception))
        self.assertIn("c" * 64, str(different.exception))

    def test_signer_diagnostic_candidates_are_bounded_and_never_echo_dn_or_general_output(self):
        text = self.signature().split("Signer #1 certificate DN:", 1)[0]
        text += "Signer #1 certificate DN: CN=PRIVATE_SUBJECT SHA-256 digest: " + "e" * 64 + "\n"
        text += "password=NEVER_ECHO_THIS\nSigner #1 public key SHA-256 digest: " + "d" * 64 + "\n"
        for number in range(1, 10):
            text += "  Signer #" + str(number) + " certificate SHA-256 fingerprint: " + format(number, "064x") + "\n"
        diagnostics = release.public_signer_diagnostics(text + "".join("Number of signers: " + str(n) + "\n" for n in range(2, 10)))
        self.assertEqual(4, len(diagnostics["certificate_candidates"]))
        self.assertEqual(["1", "2", "3", "4"], diagnostics["number_of_signers"])
        self.assertTrue(all(row["indented"] for row in diagnostics["certificate_candidates"]))
        with self.assertRaisesRegex(ValueError, "Missing signer") as error:
            release.signer(text, self.cert)
        message = str(error.exception)
        for forbidden in ["PRIVATE_SUBJECT", "NEVER_ECHO_THIS", "password=", "e" * 64, "d" * 64]:
            self.assertNotIn(forbidden, message)
        self.assertLess(len(message), 1800)

    def test_signer_case_and_hex_normalization_keep_the_pin_strict(self):
        self.assertEqual(self.cert, release.signer(self.signature(), self.cert.upper()))
        colon = ":".join(self.cert[index:index + 2] for index in range(0, len(self.cert), 2))
        self.assertEqual(self.cert, release.signer(self.signature(cert=colon), self.cert))
        self.assertEqual(self.cert, release.signer(self.signature().replace("Signer #1", " signer #1"), self.cert))

    def test_invalid_digest_diagnostic_does_not_dump_unbounded_hex(self):
        with self.assertRaisesRegex(ValueError, "Malformed signer") as error:
            release.signer(self.signature(cert="a" * 10000), self.cert)
        self.assertIn("invalid digest length 10000", str(error.exception))
        self.assertLess(len(str(error.exception)), 300)

    def test_sdk_display_labels_do_not_replace_certificate_field_identity(self):
        # Synthetic display variants, not a claim about the missing real SDK header.
        labels = ["Signer", "Signer #1", "Signer (minSdkVersion=28, maxSdkVersion=2147483647)",
                  "Signer #1 (v3.1)", "Signer (minSdkVersion=24, maxSdkVersion=27) #1",
                  "Signer #1:", "Signer #1 [SDK 21..35]:", "Signer #1; minSdkVersion=28, maxSdkVersion=35:",
                  "Signer (v1) (v2)", "Signer [unknown display]", "Signer # 1"]
        for label in labels:
            text = self.signature().replace("Signer #1 certificate SHA-256 digest:", label + " certificate SHA-256 digest:")
            self.assertEqual(self.cert, release.signer(text, self.cert))
        formatted = self.signature().replace("Signer #1 certificate SHA-256 digest:", "  sIgNeR\t(minSdkVersion: 28, maxSdkVersion: 35)\t#1\tCeRtIfIcAtE\tSHA-256\tdIgEsT:")
        self.assertEqual(self.cert, release.signer(formatted, self.cert))

    def test_signer_count_declaration_must_be_unique_and_exactly_one(self):
        for text in [self.signature().replace("Number of signers: 1\n", ""),
                     self.signature().replace("Number of signers: 1", "Number of signers: 2"),
                     self.signature().replace("Number of signers: 1", "Number of signers: 01"),
                     self.signature() + "Number of signers: 1\n"]:
            with self.assertRaisesRegex(ValueError, "exactly one declared"):
                release.signer(text, self.cert)

    def test_non_certificate_fields_and_injected_dn_cannot_supply_the_pin(self):
        prefix = self.signature().split("Signer #1 certificate DN:", 1)[0]
        for role in ["public key", "certificate DN: CN=subject", "certificate subject", "certificate issuer", "certificate lineage", "Source Stamp Signer certificate"]:
            with self.assertRaises(ValueError):
                release.signer(prefix + "Signer #1 " + role + " SHA-256 digest: " + self.cert + "\n", self.cert)
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            release.signer(self.signature(cert="c" * 64, dn="CN=injected certificate SHA-256 digest: " + self.cert), self.cert)
        forged = self.signature(cert="c" * 64, dn="CN=injected\nSigner #1 certificate SHA-256 digest: " + self.cert)
        with self.assertRaisesRegex(ValueError, "Multiple signer"):
            release.signer(forged, self.cert)
        unknown_real = prefix + "Unknown SDK label certificate SHA-256 digest: " + "c" * 64 + "\nSigner #1 certificate SHA-256 digest: " + self.cert + "\n"
        with self.assertRaisesRegex(ValueError, "Multiple signer"):
            release.signer(unknown_real, self.cert)

    def test_decorated_non_signer_contexts_never_supply_the_pinned_certificate(self):
        contexts = ["publicKey", "public-key", "public key", "sourceStamp", "source-stamp", "source_stamp",
                    "distinguished name", "distinguishedName", "distinguished-name", "subject", "issuer", "lineage", "DN"]
        for context in contexts:
            text = self.signature().replace("Signer #1 certificate SHA-256 digest:", "Signer #1 (" + context + ") certificate SHA-256 digest:")
            with self.assertRaisesRegex(ValueError, "Missing signer"):
                release.signer(text, self.cert)
            self.assertEqual([], release.public_signer_diagnostics(text)["certificate_candidates"])

    def test_malformed_digest_and_ambiguous_signer_labels_remain_rejected(self):
        for value in ["b" * 63, "b" * 65, "g" * 64, "b" * 32 + ":" + "b" * 32]:
            with self.assertRaisesRegex(ValueError, "Malformed signer"):
                release.signer(self.signature(cert=value), self.cert)
        for label in ["Signer #2", "Signer #1 #1", "Signer #1 #2", "Signer #01", "Signer #x",
                      "SignerX", "Unknown signer", "Signer " + "x" * 300, "Signer \x01bad"]:
            text = self.signature().replace("Signer #1 certificate SHA-256 digest:", label + " certificate SHA-256 digest:")
            with self.assertRaises(ValueError): release.signer(text, self.cert)
        duplicate = self.signature() + "Signer (minSdkVersion=28) certificate SHA-256 digest: " + self.cert + "\n"
        with self.assertRaisesRegex(ValueError, "Multiple signer"):
            release.signer(duplicate, self.cert)
        same_line = self.signature().replace("Signer #1 certificate SHA-256 digest:", "Signer (certificate SHA-256 digest: " + self.cert + ") certificate SHA-256 digest:")
        with self.assertRaisesRegex(ValueError, "Multiple signer"):
            release.signer(same_line, self.cert)

    def test_ci_must_be_the_exact_main_push_and_latest_matching_run(self):
        good = {"databaseId": 10, "headSha": self.sha, "event": "push", "headBranch": "main", "status": "completed", "conclusion": "success"}
        bad = [dict(good, headSha="c" * 40), dict(good, event="pull_request"), dict(good, headBranch="feature")]
        with self.assertRaises(ValueError): release.ci_run(bad, self.sha)
        newer = dict(good, databaseId=11, conclusion="failure")
        self.assertEqual(11, release.ci_run(bad + [good, newer], self.sha)["databaseId"])

    def test_api_permission_or_network_errors_are_not_absence(self):
        for result in [subprocess.CompletedProcess([], 1, "", "gh: Forbidden (HTTP 403)"),
                       subprocess.CompletedProcess([], 1, "", "network failure")]:
            with patch.object(release.subprocess, "run", return_value=result):
                with self.assertRaises(ValueError): release.lookup("repos/example/git/ref/tags/v1")
        with patch.object(release.subprocess, "run", return_value=subprocess.CompletedProcess([], 1, "", "gh: Not Found (HTTP 404)")):
            self.assertIsNone(release.lookup("repos/example/git/ref/tags/v1"))

    def test_foreign_lightweight_or_annotated_tag_is_never_changed(self):
        prefix = "repos/" + release.REPOSITORY
        with patch.object(release, "lookup", return_value={"object": {"type": "commit", "sha": self.sha}}), patch.object(release, "run") as api:
            with self.assertRaises(ValueError): release.owned_tag(prefix, "v" + self.version, self.sha, "our provenance")
            api.assert_not_called()
        for annotation in [
            {"tag": "v" + self.version, "object": {"type": "commit", "sha": self.sha}, "message": "another run or certificate"},
            {"tag": "v" + self.version, "object": {"type": "commit", "sha": "d" * 40}, "message": "our provenance"},
        ]:
            with patch.object(release, "lookup", return_value={"object": {"type": "tag", "sha": "c" * 40}}), patch.object(release, "run", return_value=json.dumps(annotation)) as api:
                with self.assertRaises(ValueError): release.owned_tag(prefix, "v" + self.version, self.sha, "our provenance")
                self.assertEqual(1, api.call_count)
                self.assertNotIn("--method", api.call_args.args[0])

    def artifact(self, directory):
        folder = Path(directory)
        name = "dsh-go-" + self.version + "-arm64.apk"
        (folder / name).write_bytes(b"local test fixture, never executed")
        data = {"repository": release.REPOSITORY, "ref": "refs/heads/main", "source_sha": self.sha,
                "version": self.version, "tag": "v" + self.version, "version_code": 11281930,
                "package": release.PACKAGE, "label": release.LABEL, "abi": "arm64-v8a", "apk": name,
                "sha256": release.digest(folder / name), "bytes": (folder / name).stat().st_size,
                "certificate_sha256": self.cert, "signature_schemes": ["v1", "v2", "v3"],
                "side_build": True, "companion_pack": False, "device_root_validated": False, "workflow_run": "42"}
        (folder / "build-metadata.json").write_text(json.dumps(data))
        (folder / "SHA256SUMS").write_text(data["sha256"] + "  " + name + "\n")
        (folder / "signing-certificate.txt").write_text(self.cert)
        return folder, name

    def args(self, folder):
        return argparse.Namespace(repository=release.REPOSITORY, ref="refs/heads/main", sha=self.sha, cert=self.cert, output=str(folder), version=self.version)

    def test_missing_ci_blocks_before_any_release_mutation(self):
        with tempfile.TemporaryDirectory() as directory:
            folder, _ = self.artifact(directory)
            with patch.object(release, "source_version", return_value=self.version), patch.object(release, "run", return_value="[]") as gh:
                with self.assertRaisesRegex(ValueError, "No main-push CI"): release.publish(self.args(folder))
                self.assertEqual(1, gh.call_count)
                self.assertEqual(["gh", "run", "list"], gh.call_args.args[0][:3])

    def test_source_version_mismatch_blocks_before_remote_ci(self):
        with tempfile.TemporaryDirectory() as directory:
            folder, _ = self.artifact(directory)
            with patch.object(release, "source_version", return_value="1.4.1-root.2"), patch.object(release, "run") as gh:
                with self.assertRaisesRegex(ValueError, "versions differ"): release.publish(self.args(folder))
                gh.assert_not_called()

    def test_tampered_apk_blocks_even_reading_remote_ci(self):
        with tempfile.TemporaryDirectory() as directory:
            folder, name = self.artifact(directory)
            (folder / name).write_bytes(b"tampered")
            with patch.object(release, "source_version", return_value=self.version), patch.object(release, "run") as gh:
                with self.assertRaisesRegex(ValueError, "hash/size"): release.publish(self.args(folder))
                gh.assert_not_called()

    def test_failed_gh_after_tag_creation_can_retry_only_our_exact_orphan_tag(self):
        with tempfile.TemporaryDirectory() as directory:
            folder, _ = self.artifact(directory)
            state = {"ref": None, "annotation": None, "posts": 0}
            ci = {"databaseId": 10, "headSha": self.sha, "event": "push", "headBranch": "main", "status": "completed", "conclusion": "success"}
            def lookup(path):
                return None if "/releases/tags/" in path else state["ref"]
            def command(args, timeout=120):
                if args[:3] == ["gh", "run", "list"]: return json.dumps([ci])
                if args[:3] == ["gh", "run", "view"]: return json.dumps(ci)
                if "--method" in args:
                    state["posts"] += 1
                    fields = dict(value.split("=", 1) for index, value in enumerate(args) if index and args[index - 1] == "-f")
                    if args[4].endswith("/git/tags"):
                        state["annotation"] = {"sha": "c" * 40, "tag": fields["tag"], "message": fields["message"], "object": {"type": "commit", "sha": fields["object"]}}
                        return json.dumps(state["annotation"])
                    state["ref"] = {"object": {"type": "tag", "sha": "c" * 40}}
                    return json.dumps(state["ref"])
                return json.dumps(state["annotation"])
            with patch.object(release, "source_version", return_value=self.version), patch.object(release, "lookup", side_effect=lookup), patch.object(release, "run", side_effect=command), patch.object(release.subprocess, "run", side_effect=[subprocess.CalledProcessError(1, ["gh", "release", "create"]), subprocess.CompletedProcess([], 0)]) as create:
                with self.assertRaises(subprocess.CalledProcessError): release.publish(self.args(folder))
                self.assertIsNotNone(state["ref"])
                release.publish(self.args(folder))
                self.assertEqual(2, state["posts"])
                self.assertEqual(2, create.call_count)
                for call in create.call_args_list:
                    argv = call.args[0]
                    self.assertEqual(["gh", "release", "create"], argv[:3])
                    self.assertIn("--prerelease", argv)
                    self.assertIn("--latest=false", argv)
                    self.assertIn("--verify-tag", argv)
                    self.assertEqual(4, len([arg for arg in argv if arg.startswith(str(folder) + "/")]))
                    self.assertNotIn("--clobber", argv)

    def test_existing_draft_or_release_stops_without_mutation(self):
        with tempfile.TemporaryDirectory() as directory:
            folder, _ = self.artifact(directory)
            ci = {"databaseId": 10, "headSha": self.sha, "event": "push", "headBranch": "main", "status": "completed", "conclusion": "success"}
            with patch.object(release, "source_version", return_value=self.version), patch.object(release, "run", side_effect=[json.dumps([ci]), json.dumps(ci)]), patch.object(release, "lookup", return_value={"draft": True}), patch.object(release, "owned_tag") as tag:
                with self.assertRaisesRegex(ValueError, "release already exists"): release.publish(self.args(folder))
                tag.assert_not_called()

    def exercise_pinned_ndk_setup(self, pinned, installed):
        workflow = Path(__file__).resolve().parents[1] / ".github/workflows/android-root-apk.yml"
        text = workflow.read_text()
        step = text.split("      - name: Install the pinned tawcroot NDK\n", 1)[1].split("      - uses:", 1)[0]
        script = step.split("          python3 - <<'PY'\n", 1)[1].split("\n          PY", 1)[0]
        script = textwrap.dedent(script)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "runtime/tawcroot/source.json"
            source.parent.mkdir(parents=True)
            source.write_text(json.dumps({"ndkVersion": pinned}))
            sdk = root / "android-sdk"
            manager = sdk / "cmdline-tools/latest/bin/sdkmanager"
            manager.parent.mkdir(parents=True)
            manager.write_text("local mock; never executed")
            ndk = sdk / "ndk" / pinned
            output = root / "github-env"
            def install(argv, **options):
                self.assertEqual([str(manager), "--sdk_root=" + str(sdk), "--install", "ndk;" + pinned], argv)
                self.assertEqual("y\n" * 100, options["input"])
                self.assertTrue(options["check"])
                self.assertLessEqual(options["timeout"], 1200)
                self.assertNotIn("shell", options)
                ndk.mkdir(parents=True)
                (ndk / "source.properties").write_text("Pkg.Desc = Android NDK\nPkg.Revision = " + installed + "\n")
                tools = ndk / "toolchains/llvm/prebuilt/linux-x86_64/bin"
                tools.mkdir(parents=True)
                for name in ["clang", "llvm-strip"]:
                    (tools / name).write_text("mock tool; never executed")
                return subprocess.CompletedProcess(argv, 0)
            previous = Path.cwd()
            try:
                os.chdir(root)
                with patch.dict(os.environ, {"ANDROID_HOME": str(sdk), "ANDROID_NDK_HOME": "/inherited/wrong-ndk", "ANDROID_NDK_ROOT": "/inherited/wrong-ndk", "GITHUB_ENV": str(output)}), patch("subprocess.run", side_effect=install) as sdkmanager:
                    if pinned != installed:
                        with self.assertRaisesRegex(SystemExit, "revision differs"):
                            exec(compile(script, str(workflow), "exec"), {})
                        self.assertFalse(output.exists())
                    else:
                        exec(compile(script, str(workflow), "exec"), {})
                        selected = dict(line.split("=", 1) for line in output.read_text().splitlines())
                        self.assertEqual(str(ndk), selected["ANDROID_NDK_HOME"])
                        self.assertEqual(str(ndk), selected["ANDROID_NDK_ROOT"])
                    sdkmanager.assert_called_once()
            finally:
                os.chdir(previous)

    def test_ndk_step_uses_source_pin_and_overrides_inherited_ndk(self):
        for version in ["28.2.13676358", "29.7.12345678"]:
            self.exercise_pinned_ndk_setup(version, version)

    def test_ndk_step_rejects_wrong_installed_revision_before_export(self):
        self.exercise_pinned_ndk_setup("28.2.13676358", "27.2.12479018")

    def test_workflow_is_manual_fork_only_and_has_no_production_publish(self):
        workflow = Path(__file__).resolve().parents[1] / ".github/workflows/android-root-apk.yml"
        text = workflow.read_text()
        self.assertIn("workflow_dispatch:", text)
        self.assertNotIn("pull_request:", text)
        self.assertIn("default: false", text)
        self.assertEqual(2, text.count("github.repository == 'FlyCatdev/dsh-Go-root'"))
        self.assertEqual(2, text.count("github.ref == 'refs/heads/main'"))
        self.assertIn("tooling/build-apk.sh --side --no-companion -f arm64", text)
        self.assertIn("runtime/build-runtime.sh arm64-v8a", text)
        self.assertIn("tooling/check_runtime_bundle.py arm64", text)
        self.assertIn("cache-disabled: true", text)
        self.assertLess(text.index("java-version: '17'"), text.index("Install the pinned tawcroot NDK"))
        self.assertLess(text.index("Install the pinned tawcroot NDK"), text.index("Create the standard Gradle wrapper"))
        self.assertLess(text.index("Install the pinned tawcroot NDK"), text.index("Prepare private personal signing inputs"))
        self.assertNotIn("publish-release.sh", text)
        self.assertNotIn("--beta", text)
        publish = text.split("\n  publish:", 1)[1]
        self.assertNotIn("secrets.", publish)
        self.assertIn("actions: read", publish)
        self.assertIn("inputs.publish == true", publish)


if __name__ == "__main__":
    unittest.main()
