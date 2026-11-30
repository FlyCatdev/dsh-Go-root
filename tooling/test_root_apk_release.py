import argparse
import base64
import contextlib
import hashlib
import io
import importlib.util
import json
import os
import re
import shlex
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
    public_der = b"\x30\x03\x02\x01\x01"  # Public record fixture, not a real signing key.
    cert = hashlib.sha256(public_der).hexdigest()
    version = "1.4.1-root.23"
    sequence = "23"
    workflow_id = 77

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

    def test_source_base_and_owning_run_generate_artifact_version(self):
        with tempfile.TemporaryDirectory() as directory:
            pubspec = Path(directory) / "pubspec.yaml"
            for version in ["1.4.1", "1.4.1-root.2"]:
                pubspec.write_text("version: " + version + "+1\n")
                self.assertEqual("1.4.1", release.source_version(pubspec))
                self.assertEqual(self.version, release.artifact_version(pubspec, self.sequence))
                self.assertEqual(self.version, release.checked_version(pubspec, self.version, self.sequence))
            for version in ["1.4.1-beta.1", "1.4.1-root.0", "1.4.1-root.1;echo", "v1.4.1", "1.4"]:
                pubspec.write_text("version: " + version + "+1\n")
                with self.assertRaises(ValueError): release.source_version(pubspec)
            pubspec.write_text("version: 1.4.1+1\n")
            for sequence in ["0", "-1", "1;echo", "1.0", "01", True]:
                with self.assertRaises(ValueError): release.artifact_version(pubspec, sequence)
            for version, sequence in [("1.4.2-root.23", "23"), (self.version, "24"), ("1.4.1", "23")]:
                with self.assertRaises(ValueError): release.checked_version(pubspec, version, sequence)

    def test_repository_ref_and_exact_sha_are_required(self):
        release.context(release.REPOSITORY, "refs/heads/main", self.sha)
        for repository, ref, sha in [("ccch1mneyyy/dsh-Go", "refs/heads/main", self.sha),
                                     (release.REPOSITORY, "refs/heads/feature", self.sha),
                                     (release.REPOSITORY, "refs/heads/main", "main")]:
            with self.assertRaises(ValueError): release.context(repository, ref, sha)

    def badge(self, package=release.PACKAGE, version=None, code="11281930", label=release.LABEL):
        return ("package: name='" + package + "' versionCode='" + code + "' versionName='" + (version or self.version) + "'\n"
                "application-label:'" + label + "'\n")

    def test_original_package_label_and_real_version_code(self):
        self.assertEqual(11281930, release.badging(self.badge(), self.version))
        for text in [self.badge(package="io.github.ccch1mneyyy.dsh_app.test"), self.badge(code="1"),
                     self.badge(version="1.4.1"), self.badge(label="DSH Go 测试")]:
            with self.assertRaises(ValueError): release.badging(text, self.version)

    def certificate_record(self, **changes):
        record = {"schema": 1, "verified": True, "v1": True, "v2": True, "v3": True,
                  "signer_count": 1, "certificate_der_base64": base64.b64encode(self.public_der).decode("ascii"),
                  "android_debug": False}
        record.update(changes)
        return record

    def test_canonical_record_requires_real_verification_and_every_scheme(self):
        self.assertEqual(self.cert, release.signer(self.certificate_record(), self.cert.upper()))
        for field in ["verified", "v1", "v2", "v3"]:
            with self.assertRaisesRegex(ValueError, "v1, v2 and v3"):
                release.signer(self.certificate_record(**{field: False}), self.cert)
        with self.assertRaisesRegex(ValueError, "Android Debug"):
            release.signer(self.certificate_record(android_debug=True), self.cert)
        with self.assertRaises(ValueError): release.signer(self.certificate_record(), "aa:bb")

    def test_canonical_record_schema_and_flags_are_strictly_typed(self):
        malformed = [None, [], "Signer #1 certificate SHA-256 digest: " + self.cert,
                     self.certificate_record(schema=True), self.certificate_record(schema=2),
                     self.certificate_record(subject_dn="PRIVATE_SUBJECT")]
        missing = self.certificate_record(); missing.pop("certificate_der_base64"); malformed.append(missing)
        for field in ["verified", "v1", "v2", "v3", "android_debug"]:
            malformed.extend(self.certificate_record(**{field: value}) for value in [1, "true", None])
        for record in malformed:
            with self.assertRaises(ValueError) as error: release.signer(record, self.cert)
            self.assertNotIn("PRIVATE_SUBJECT", str(error.exception))

    def test_canonical_record_requires_exactly_one_current_certificate(self):
        for count in [0, 2, True, "1", 1.0, None]:
            with self.assertRaisesRegex(ValueError, "one current signer"):
                release.signer(self.certificate_record(signer_count=count), self.cert)
        for value in [None, "", [], 1]:
            with self.assertRaisesRegex(ValueError, "Missing current signer"):
                release.signer(self.certificate_record(certificate_der_base64=value), self.cert)
        forged = self.certificate_record(certificate_der_base64=None, public_key_sha256=self.cert)
        with self.assertRaises(ValueError): release.signer(forged, self.cert)

    def test_base64_certificate_encoding_must_be_valid_and_canonical(self):
        encoded = self.certificate_record()["certificate_der_base64"]
        for value in ["***", "not ASCII \u79d8", encoded + "\n", encoded + "=", " "]:
            with self.assertRaises(ValueError):
                release.signer(self.certificate_record(certificate_der_base64=value), self.cert)
        alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
        alternate = encoded[:-2] + alphabet[alphabet.index(encoded[-2]) | 1] + encoded[-1]
        self.assertEqual(self.public_der, base64.b64decode(alternate, validate=True))
        with self.assertRaisesRegex(ValueError, "Noncanonical"):
            release.signer(self.certificate_record(certificate_der_base64=alternate), self.cert)

    def test_only_canonical_current_der_hash_is_compared_to_the_pin(self):
        wrong = self.certificate_record(certificate_der_base64=base64.b64encode(b"different public certificate").decode("ascii"))
        with self.assertRaisesRegex(ValueError, "Signing certificate SHA-256 mismatch") as error:
            release.signer(wrong, self.cert)
        message = str(error.exception)
        self.assertIn("expected_sha256=" + self.cert, message)
        self.assertIn("observed_sha256=" + hashlib.sha256(b"different public certificate").hexdigest(), message)
        self.assertNotIn(wrong["certificate_der_base64"], message)
        self.assertLess(len(message), 230)

    def test_sdk_api_invocation_uses_same_build_tools_jar_and_fixed_public_helper(self):
        with tempfile.TemporaryDirectory() as directory:
            sdk = Path(directory)
            script = sdk / "apksigner"; script.write_text("not executed")
            jar = sdk / "lib/apksigner.jar"; jar.parent.mkdir(); jar.write_bytes(b"mock classpath, never executed")
            record = self.certificate_record()
            with patch.object(release, "run", return_value=json.dumps(record)) as java:
                self.assertEqual(record, release.canonical_certificate(script, "public.apk"))
                argv = java.call_args.args[0]
                self.assertEqual(["java", "--class-path", str(jar)], argv[:3])
                self.assertEqual("RootApkCertificateVerifier.java", Path(argv[3]).name)
                self.assertEqual("public.apk", argv[4])
            for output in ["PRIVATE_DN\n" + json.dumps(record), "Signer #1 certificate SHA-256 digest: " + self.cert]:
                with patch.object(release, "run", return_value=output):
                    with self.assertRaisesRegex(ValueError, "Canonical SDK certificate verification failed") as error:
                        release.canonical_certificate(script, "public.apk")
                    self.assertNotIn("PRIVATE_DN", str(error.exception))
            jar.unlink()
            with patch.object(release, "run") as java:
                with self.assertRaisesRegex(ValueError, "inputs are missing"):
                    release.canonical_certificate(script, "public.apk")
                java.assert_not_called()

    def test_public_java_helper_uses_verified_current_certificates_not_text_or_keytool(self):
        source = MODULE.with_name("RootApkCertificateVerifier.java").read_text()
        for expression in [".setMinCheckedPlatformVersion(21)", "result.isVerified()", "result.isVerifiedUsingV1Scheme()",
                           "result.isVerifiedUsingV2Scheme()", "result.isVerifiedUsingV3Scheme()", "result.getSignerCertificates()",
                           "certificate.getEncoded()", "certificate.getSubjectX500Principal()", "new LdapName"]:
            self.assertIn(expression, source)
        self.assertNotIn("keytool", source)
        self.assertFalse(hasattr(release, "public_signer_diagnostics"))
        self.assertFalse(hasattr(release, "excluded_certificate_context"))

    def test_signing_runner_prechecks_only_public_der(self):
        text = (MODULE.parents[1] / ".github/workflows/android-root-apk.yml").read_text()
        step = text.split("      - name: Prepare isolated personal signing inputs\n", 1)[1].split("          PYKEY", 1)[0]
        self.assertIn("ROOT_ANDROID_CERT_SHA256: ${{ vars.ROOT_ANDROID_CERT_SHA256 }}", step)
        self.assertNotIn("key.properties", step)
        code = textwrap.dedent("          exported = subprocess.run" + step.split("          exported = subprocess.run", 1)[1])
        public_der = b"synthetic public DER; no private key"
        fingerprint = hashlib.sha256(public_der).hexdigest()
        for expected in [fingerprint, "0" * 64]:
            captured = io.StringIO()
            with patch.dict(os.environ, {"ROOT_ANDROID_KEY_ALIAS": "synthetic-alias", "ROOT_ANDROID_STORE_PASSWORD": "SYNTHETIC_PRIVATE_PASSWORD"}), patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, public_der, b"UNSAFE_STDERR")) as keytool, contextlib.redirect_stdout(captured):
                scope = {"subprocess": subprocess, "hashlib": hashlib, "os": os, "key": Path("/synthetic/not-read.p12"), "expected": expected}
                if expected == fingerprint: exec(compile(code, "workflow", "exec"), scope)
                else:
                    with self.assertRaises(SystemExit): exec(compile(code, "workflow", "exec"), scope)
                argv = keytool.call_args.args[0]
                self.assertIn("-storepass:env", argv)
                self.assertNotIn("SYNTHETIC_PRIVATE_PASSWORD", argv)
                self.assertTrue(keytool.call_args.kwargs["capture_output"])
            self.assertNotIn("SYNTHETIC_PRIVATE_PASSWORD", captured.getvalue())
            self.assertNotIn("UNSAFE_STDERR", captured.getvalue())
            self.assertNotIn("synthetic public DER", captured.getvalue())

    def ci(self, **changes):
        row = {"id": 10, "head_sha": self.sha, "event": "push", "head_branch": "main", "status": "completed", "conclusion": "success",
               "workflow_id": self.workflow_id, "path": release.CI_PATH,
               "repository": {"full_name": release.REPOSITORY}, "head_repository": {"full_name": release.REPOSITORY}}
        row.update(changes)
        return row

    def test_ci_accepts_only_known_workflow_own_main_and_exact_sha(self):
        good = self.ci()
        dispatch = self.ci(id=11, event="workflow_dispatch")
        for changes in [{"head_sha": "c" * 40}, {"event": "pull_request"}, {"event": "schedule"}, {"head_branch": "feature"},
                        {"workflow_id": 99}, {"path": ".github/workflows/fake-ci.yml"},
                        {"repository": {"full_name": "other/repo"}}, {"head_repository": {"full_name": "other/repo"}}]:
            self.assertFalse(release.trusted_ci(self.ci(**changes), self.sha, self.workflow_id))
        self.assertEqual(11, release.ci_run([good, dispatch], self.sha, self.workflow_id)["id"])
        newer = self.ci(id=12, conclusion="failure")
        self.assertEqual(12, release.ci_run([good, newer], self.sha, self.workflow_id)["id"])
        with self.assertRaises(ValueError): release.ci_run([], self.sha, self.workflow_id)

    def test_workflow_run_trigger_is_verified_against_api_not_name_alone(self):
        event = {"workflow_run": self.ci()}
        def github(path):
            return {"id": self.workflow_id, "path": release.CI_PATH} if path == "actions/workflows/ci.yml" else self.ci()
        with patch.object(release, "github", side_effect=github):
            self.assertEqual({"sha": self.sha, "automatic": True, "publish": True},
                             release.source_event(event, "workflow_run", release.REPOSITORY, "refs/heads/main", self.sha))
        for changes in [{"conclusion": "failure"}, {"status": "in_progress"}, {"workflow_id": 88}, {"head_branch": "feature"},
                        {"event": "pull_request"}, {"head_repository": {"full_name": "attacker/repo"}}]:
            with patch.object(release, "github", side_effect=github):
                with self.assertRaises(ValueError): release.source_event({"workflow_run": self.ci(**changes)}, "workflow_run", release.REPOSITORY, "refs/heads/main", self.sha)
        with patch.object(release, "github", side_effect=[{"id": self.workflow_id, "path": release.CI_PATH}, self.ci(conclusion="cancelled")]):
            with self.assertRaises(ValueError): release.source_event(event, "workflow_run", release.REPOSITORY, "refs/heads/main", self.sha)

    def test_manual_build_input_is_typed_and_never_uses_pr(self):
        for value, expected in [(False, False), (True, True), ("false", False), ("true", True)]:
            result = release.source_event({"inputs": {"publish": value}}, "workflow_dispatch", release.REPOSITORY, "refs/heads/main", self.sha)
            self.assertIs(result["publish"], expected)
            self.assertFalse(result["automatic"])
        for value in ["yes", 1, [], {}]:
            with self.assertRaises(ValueError): release.source_event({"inputs": {"publish": value}}, "workflow_dispatch", release.REPOSITORY, "refs/heads/main", self.sha)
        with self.assertRaises(ValueError): release.source_event({}, "pull_request", release.REPOSITORY, "refs/heads/main", self.sha)

    def test_automated_dispatch_source_assertion_blocks_main_race_before_build(self):
        for value in ["", self.sha]:
            result = release.source_event({"inputs": {"publish": "true", "expected_source_sha": value}},
                                          "workflow_dispatch", release.REPOSITORY, "refs/heads/main", self.sha)
            self.assertTrue(result["publish"])
        for value in ["b" * 40, "bad", None, 1, []]:
            with self.assertRaisesRegex(ValueError, "source SHA changed"):
                release.source_event({"inputs": {"publish": "true", "expected_source_sha": value}},
                                     "workflow_dispatch", release.REPOSITORY, "refs/heads/main", self.sha)
        text = (MODULE.parents[1] / ".github/workflows/android-root-apk.yml").read_text()
        self.assertIn("expected_source_sha:", text)
        self.assertIn("'Root APK build-only'", text)
        self.assertIn("github.event.workflow_run.head_sha || github.sha", text)

    def test_publish_ci_gate_rechecks_known_workflow_and_final_exact_result(self):
        workflow = {"id": self.workflow_id, "path": release.CI_PATH}
        for final in [self.ci(), self.ci(event="workflow_dispatch")]:
            with patch.object(release, "github", side_effect=[workflow, {"workflow_runs": [final]}, final]) as api:
                release.require_ci(self.sha)
                self.assertIn("actions/workflows/77/runs?branch=main&head_sha=" + self.sha, api.call_args_list[1].args[0])
        for changed in [{"conclusion": "failure"}, {"head_sha": "c" * 40}, {"path": ".github/workflows/other.yml"}, {"event": "pull_request"}]:
            with patch.object(release, "github", side_effect=[workflow, {"workflow_runs": [self.ci()]}, self.ci(**changed)]):
                with self.assertRaisesRegex(ValueError, "did not succeed"): release.require_ci(self.sha)
        pending = self.ci(status="in_progress", conclusion=None)
        with patch.object(release, "github", side_effect=[workflow, {"workflow_runs": [pending]}, self.ci()]), patch.object(release.subprocess, "run") as watch:
            release.require_ci(self.sha)
            self.assertIn("watch", watch.call_args.args[0])
            self.assertEqual(2700, watch.call_args.kwargs["timeout"])

    def test_automatic_rerun_skip_requires_own_published_source_and_cert(self):
        provenance = {"repository": release.REPOSITORY, "workflow": release.ROOT_WORKFLOW,
                      "run_id": "42", "source_sha": self.sha, "certificate_sha256": self.cert}
        tag = "v" + self.version
        published = {"tag_name": tag, "draft": False, "published_at": "2026-11-30T00:00:00Z"}
        annotation = {"object": {"sha": self.sha}, "message": "DSH Root APK workflow provenance\n" + json.dumps(provenance)}
        def api(path): return [published] if path == "releases?per_page=100" else annotation
        ref = {"object": {"type": "tag", "sha": "c" * 40}}
        with patch.object(release, "github", side_effect=api), patch.object(release, "lookup", return_value=ref):
            self.assertTrue(release.already_published(self.sha, self.cert))
            self.assertFalse(release.already_published("d" * 40, self.cert))
            self.assertFalse(release.already_published(self.sha, "e" * 64))
        with patch.object(release, "github", return_value=[dict(published, draft=True)]), patch.object(release, "lookup") as lookup:
            self.assertFalse(release.already_published(self.sha, self.cert))
            lookup.assert_not_called()
        with patch.object(release, "github", side_effect=api), patch.object(release, "lookup", return_value={"object": {"type": "commit", "sha": self.sha}}):
            self.assertFalse(release.already_published(self.sha, self.cert))

    def test_prepare_skips_published_source_for_explicit_and_event_publication_only(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pubspec = root / "pubspec.yaml"; pubspec.write_text("version: 1.4.1+1\n")
            event = root / "event.json"; event.write_text("{}")
            for automatic, publishing, skip in [(True, True, True), (False, True, True), (False, False, False)]:
                output = root / ("outputs-" + str(automatic) + str(publishing))
                args = argparse.Namespace(repository=release.REPOSITORY, ref="refs/heads/main", sha=self.sha, cert=self.cert,
                                          event_file=str(event), event_name="workflow_run" if automatic else "workflow_dispatch",
                                          pubspec=str(pubspec), sequence=self.sequence)
                with patch.object(release, "source_event", return_value={"sha": self.sha, "automatic": automatic, "publish": publishing}), patch.object(release, "run", return_value=self.sha), patch.object(release, "already_published", return_value=True) as published, patch.dict(os.environ, {"GITHUB_OUTPUT": str(output)}), contextlib.redirect_stdout(io.StringIO()):
                    release.prepare(args)
                    values = dict(line.split("=", 1) for line in output.read_text().splitlines())
                    self.assertEqual(self.sha, values["sha"])
                    self.assertEqual(self.version, values["version"])
                    self.assertEqual(str(skip).lower(), values["skip"])
                    self.assertEqual(1 if publishing else 0, published.call_count)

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
                "side_build": False, "companion_pack": False, "device_root_validated": False, "workflow_run": "42"}
        (folder / "build-metadata.json").write_text(json.dumps(data))
        (folder / "SHA256SUMS").write_text(data["sha256"] + "  " + name + "\n")
        (folder / "signing-certificate.txt").write_text(self.cert)
        return folder, name

    def args(self, folder):
        return argparse.Namespace(repository=release.REPOSITORY, ref="refs/heads/main", sha=self.sha, cert=self.cert, output=str(folder), version=self.version, sequence=self.sequence)

    def test_missing_ci_blocks_before_any_release_mutation(self):
        with tempfile.TemporaryDirectory() as directory:
            folder, _ = self.artifact(directory)
            with patch.object(release, "source_version", return_value="1.4.1"), patch.object(release, "require_ci", side_effect=ValueError("No trusted main CI")), patch.object(release, "owned_tag") as tag:
                with self.assertRaisesRegex(ValueError, "No trusted main CI"): release.publish(self.args(folder))
                tag.assert_not_called()

    def test_source_version_mismatch_blocks_before_remote_ci(self):
        with tempfile.TemporaryDirectory() as directory:
            folder, _ = self.artifact(directory)
            with patch.object(release, "source_version", return_value="1.4.2"), patch.object(release, "run") as gh:
                with self.assertRaisesRegex(ValueError, "source base"): release.publish(self.args(folder))
                gh.assert_not_called()

    def test_publish_rejects_side_package_or_side_metadata_before_remote_access(self):
        for changes in [{"package": "io.github.ccch1mneyyy.dsh_app.test", "label": "DSH Go 测试", "side_build": True},
                        {"side_build": True}, {"side_build": 0}, {"side_build": "false"}, {"side_build": None}]:
            with tempfile.TemporaryDirectory() as directory:
                folder, _ = self.artifact(directory)
                path = folder / "build-metadata.json"
                data = json.loads(path.read_text()); data.update(changes); path.write_text(json.dumps(data))
                with patch.object(release, "source_version", return_value="1.4.1"), patch.object(release, "run") as gh:
                    with self.assertRaisesRegex(ValueError, "identity or certificate"):
                        release.publish(self.args(folder))
                    gh.assert_not_called()

    def test_tampered_apk_blocks_even_reading_remote_ci(self):
        with tempfile.TemporaryDirectory() as directory:
            folder, name = self.artifact(directory)
            (folder / name).write_bytes(b"tampered")
            with patch.object(release, "source_version", return_value="1.4.1"), patch.object(release, "run") as gh:
                with self.assertRaisesRegex(ValueError, "hash/size"): release.publish(self.args(folder))
                gh.assert_not_called()

    def test_failed_gh_after_tag_creation_can_retry_only_our_exact_orphan_tag(self):
        with tempfile.TemporaryDirectory() as directory:
            folder, _ = self.artifact(directory)
            state = {"ref": None, "annotation": None, "posts": 0}
            ci = self.ci()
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
            with patch.object(release, "source_version", return_value="1.4.1"), patch.object(release, "require_ci"), patch.object(release, "lookup", side_effect=lookup), patch.object(release, "run", side_effect=command), patch.object(release.subprocess, "run", side_effect=[subprocess.CalledProcessError(1, ["gh", "release", "create"]), subprocess.CompletedProcess([], 0)]) as create:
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
                    notes = Path(argv[argv.index("--notes-file") + 1]).read_text()
                    for warning in ["same application ID", "different personal signing key", "securely back up", "No phone installation", "root.1 side package"]:
                        self.assertIn(warning, notes)

    def test_existing_draft_or_release_stops_without_mutation(self):
        with tempfile.TemporaryDirectory() as directory:
            folder, _ = self.artifact(directory)
            ci = self.ci()
            with patch.object(release, "source_version", return_value="1.4.1"), patch.object(release, "require_ci"), patch.object(release, "lookup", return_value={"draft": True}), patch.object(release, "owned_tag") as tag:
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

    def test_workflow_build_command_forwards_root_channel_to_flutter(self):
        root = MODULE.parents[1]
        text = (root / ".github/workflows/android-root-apk.yml").read_text()
        command = re.search(r'(?m)^\s*(tooling/build-apk\.sh[^\n]+\\\n\s+[^\n]+)', text).group(1)
        command = command.replace("\\\n", " ").replace('"$ARTIFACT_VERSION"', '"1.5.0-root.999"')
        args = shlex.split(command)
        args.insert(1, "--dry-run")
        result = subprocess.run(["bash", *args], cwd=root, capture_output=True, text=True, check=True)
        self.assertIn("--dart-define=DSH_ROOT_UPDATE_CHANNEL=true", result.stdout)
        self.assertIn("1.5.0-root.999", result.stdout)

    def test_pipeline_isolates_personal_signing_from_build_hooks(self):
        text = (MODULE.parents[1] / ".github/workflows/android-root-apk.yml").read_text()
        self.assertIn("workflow_dispatch:", text)
        self.assertIn("workflow_run:", text)
        self.assertIn("workflows: [CI]", text)
        self.assertNotIn("pull_request:", text)
        self.assertIn("default: false", text)
        build = text.split("\n  build:", 1)[1].split("\n  sign:", 1)[0]
        sign = text.split("\n  sign:", 1)[1].split("\n  publish:", 1)[0]
        publish = text.split("\n  publish:", 1)[1]
        self.assertNotIn("secrets.", build)
        self.assertNotIn("root-release.p12", build)
        self.assertIn("test ! -e app/android/key.properties", build)
        self.assertIn("tooling/build-apk.sh --no-companion --no-star -f arm64 --build-name", build)
        self.assertIn("--dart-define=DSH_ROOT_UPDATE_CHANNEL=true", build)
        self.assertIn("runtime/build-runtime.sh arm64-v8a", build)
        self.assertIn("tooling/check_runtime_bundle.py arm64", build)
        self.assertIn("cache-disabled: true", build)
        self.assertIn("name: root-apk-staging-arm64", build)
        self.assertIn("path: app/build/app/outputs/flutter-apk/app-arm64-release.apk", build)
        self.assertNotIn("flutter ", sign)
        self.assertNotIn("npm ", sign)
        self.assertNotIn("gradle ", sign)
        self.assertNotIn("key.properties", sign)
        self.assertIn('"$ROOT_SIGNING_TOOLS/apksigner" sign', sign)
        self.assertIn("--ks-pass env:ROOT_ANDROID_STORE_PASSWORD", sign)
        self.assertIn("--key-pass env:ROOT_ANDROID_KEY_PASSWORD", sign)
        self.assertNotIn("--append-signature", sign)
        for scheme in ["v1", "v2", "v3"]:
            self.assertIn("--" + scheme + "-signing-enabled true", sign)
        self.assertIn("--sha \"$SOURCE_SHA\"", sign)
        self.assertNotIn("secrets.", publish)
        self.assertIn("contents: write", publish)
        self.assertIn("actions: read", publish)
        self.assertIn("--sequence \"$GITHUB_RUN_NUMBER\"", publish)
        self.assertNotIn("publish-release.sh", text)
        self.assertNotIn("--side", text)
        self.assertNotIn("--beta", text)
        self.assertNotIn("GITHUB_SHA:", text)



if __name__ == "__main__":
    unittest.main()
