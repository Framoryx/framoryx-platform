import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "scripts"))


def load(name, relative):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


PKG = load("framoryx_package_bundle", "scripts/package-bundle.py")
REL = load("framoryx_release_workload", "scripts/release-workload.py")
BOOT = PKG.load_bootstrap()
from test_kubernetes_bootstrap import inventory

PLATFORM_COMMIT = "a" * 40
FORBIDDEN_PARTS = {
    ".git",
    ".github",
    "terraform",
    "foundation",
    "tests",
    "__pycache__",
    ".terraform",
    ".ruff_cache",
}
FORBIDDEN_NAMES = {"cloud.py", "platform_cloud.py"}


def clean_state():
    return PLATFORM_COMMIT, ""


def workflow(name):
    return yaml.safe_load((ROOT / ".github/workflows" / name).read_text())


class BundleFixture(unittest.TestCase):
    def setUp(self):
        self.temporary = Path(tempfile.mkdtemp(prefix="framoryx-bundle-test-"))
        self.addCleanup(shutil.rmtree, self.temporary, True)
        self.inventory_path = self.temporary / "inventory.json"
        self.inventory_path.write_text(json.dumps(inventory()))
        self.output = self.temporary / "platform.tar.gz"

    def package(self, state=clean_state, output=None):
        with contextlib.redirect_stdout(io.StringIO()):
            return PKG.package(self.inventory_path, output or self.output, state)


class BundleContentTest(BundleFixture):
    def test_archive_contains_only_allowlisted_files_and_inventory(self):
        result = self.package()
        with tarfile.open(self.output, "r:gz") as archive:
            members = archive.getmembers()
            names = [item.name for item in members]
            self.assertEqual(
                sorted(names), sorted([*PKG.BUNDLE_FILES, PKG.INVENTORY_NAME])
            )
            self.assertEqual(len(names), len(set(names)))
            for item in members:
                path = PurePosixPath(item.name)
                self.assertTrue(item.isfile(), item.name)
                self.assertFalse(path.is_absolute())
                self.assertNotIn("..", path.parts)
                self.assertFalse(set(path.parts) & FORBIDDEN_PARTS, item.name)
                self.assertNotIn(path.name, FORBIDDEN_NAMES)
                self.assertFalse(path.name.endswith((".pyc", ".tfstate", ".hcl")))
                self.assertEqual((item.uid, item.gid, item.mtime), (0, 0, 0))
            inventory_member = archive.getmember(PKG.INVENTORY_NAME)
            self.assertEqual(inventory_member.mode, 0o600)
            self.assertEqual(
                json.loads(archive.extractfile(inventory_member).read()), inventory()
            )
            for relative in PKG.BUNDLE_FILES:
                self.assertEqual(
                    archive.extractfile(relative).read(), (ROOT / relative).read_bytes()
                )
        data = self.output.read_bytes()
        self.assertEqual(result["sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual(result["size"], len(data))
        self.assertEqual(result["entrypoint"], "scripts/bootstrap-kubernetes.py")
        self.assertEqual(result["inventory"], "inventory.json")
        self.assertEqual(result["platformCommit"], PLATFORM_COMMIT)
        self.assertEqual(result["infrastructureCommit"], "c" * 40)
        self.assertEqual(result["clusters"], ["hml-1", "hml-2"])
        self.assertEqual(self.output.stat().st_mode & 0o777, 0o600)

    def test_archive_is_reproducible(self):
        first = self.package()
        second = self.package(output=self.temporary / "again.tar.gz")
        self.assertEqual(first["sha256"], second["sha256"])

    def test_result_contains_no_cluster_secrets_or_endpoints(self):
        result = json.dumps(self.package())
        self.assertNotIn("eks.amazonaws.com", result)
        self.assertNotIn(inventory()["clusters"]["hml-1"]["certificate_authority_data"], result)

    def test_bundle_covers_every_file_read_by_bootstrap(self):
        grafana = load("framoryx_grafana_cloud", "scripts/grafana-cloud.py")
        referenced = [
            BOOT.CHARTS,
            BOOT.ARGOCD_VALUES,
            BOOT.OBSERVABILITY_CHARTS,
            BOOT.OBSERVABILITY_VALUES,
            BOOT.GRAFANA_SCRIPT,
            BOOT.INVENTORY_SCHEMA,
            grafana.DASHBOARD,
            ROOT / PKG.ENTRYPOINT,
            ROOT / "scripts/platform_runtime.py",
        ]
        for path in referenced:
            self.assertIn(str(path.relative_to(ROOT)), PKG.BUNDLE_FILES)

    def test_extracted_bundle_runs_without_repository_or_infrastructure_code(self):
        self.package()
        extracted = self.temporary / "platform"
        extracted.mkdir()
        with tarfile.open(self.output, "r:gz") as archive:
            archive.extractall(extracted, filter="data")
        environment = {
            key: value for key, value in os.environ.items() if key != "PYTHONPATH"
        }
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-c",
                "import importlib.util, json, sys;"
                "spec = importlib.util.spec_from_file_location('b', 'scripts/bootstrap-kubernetes.py');"
                "module = importlib.util.module_from_spec(spec);"
                "spec.loader.exec_module(module);"
                "assert 'platform_cloud' not in sys.modules;"
                "assert 'yaml' not in sys.modules;"
                "print(json.dumps(module.validate_inventory(module.load_json('inventory.json', 'i'))['commit']))",
            ],
            cwd=extracted,
            env=environment,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), PLATFORM_COMMIT)


class BundleRejectionTest(BundleFixture):
    def assert_rejected(self, state=clean_state, output=None):
        with self.assertRaises(PKG.CloudError):
            self.package(state, output)
        self.assertFalse((output or self.output).exists())

    def test_legacy_or_invalid_inventory_is_rejected_before_writing(self):
        legacy = inventory()
        legacy["config"] = {"workload_identities": {}}
        for document in [legacy, dict(inventory(), schemaVersion=2), {}]:
            with self.subTest(document=list(document)):
                self.inventory_path.write_text(json.dumps(document))
                self.assert_rejected()

    def test_platform_revision_must_match_checkout(self):
        self.assert_rejected(lambda: ("b" * 40, ""))

    def test_modified_bundle_files_are_rejected(self):
        self.assert_rejected(lambda: (PLATFORM_COMMIT, " M scripts/platform_runtime.py"))

    def test_output_inside_repository_is_rejected(self):
        self.assert_rejected(output=ROOT / "platform-test-bundle.tar.gz")
        self.assert_rejected(output=ROOT / "scripts" / "platform-test-bundle.tar.gz")

    def test_symlinked_source_is_rejected(self):
        fake = self.temporary / "repository"
        for relative in PKG.BUNDLE_FILES:
            target = fake / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / relative, target)
        (fake / "kubernetes/charts.json").unlink()
        (fake / "kubernetes/charts.json").symlink_to(ROOT / "kubernetes/charts.json")
        with patch.object(PKG, "REPOSITORY", fake), self.assertRaises(PKG.CloudError):
            PKG.build_archive(b"{}")

    def test_cli_reports_failure_without_traceback(self):
        self.inventory_path.write_text(json.dumps({"schemaVersion": 1}))
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = PKG.main(
                ["--inventory", str(self.inventory_path), "--output", str(self.output)]
            )
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(output.getvalue())["event"], "platform.bundle.failed")
        self.assertFalse(self.output.exists())

    def test_checkout_state_uses_git_for_head_and_bundle_paths(self):
        calls = []

        def fake_run(args, **kwargs):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0, PLATFORM_COMMIT + "\n", "")

        with patch.object(PKG.subprocess, "run", fake_run):
            head, _ = PKG.checkout_state()
        self.assertEqual(head, PLATFORM_COMMIT)
        self.assertEqual(calls[0][-2:], ["rev-parse", "HEAD"])
        self.assertEqual(calls[1][-len(PKG.BUNDLE_FILES):], list(PKG.BUNDLE_FILES))


class ReleaseTest(unittest.TestCase):
    ENVIRONMENT = {
        "GITHUB_REF": "refs/heads/main",
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "GITHUB_REPOSITORY": "Framoryx/framoryx-platform",
    }

    def fake_git(self, remote="https://github.com/Framoryx/framoryx-platform", tags=None):
        tags = tags or {}
        calls = []
        releases = json.loads(REL.RELEASES.read_text())

        def git(*args, check=True):
            calls.append(list(args))
            stdout, code = "", 0
            if args[:2] == ("remote", "get-url"):
                stdout = remote + "\n"
            elif args[0] == "show":
                commit = args[1].split(":")[0]
                version = next(key for key, value in releases.items() if value == commit)
                stdout = "version: " + version + "\n"
            elif args[0] == "rev-parse":
                tag = args[2].split("^")[0]
                stdout, code = (tags[tag], 0) if tag in tags else ("", 1)
            return subprocess.CompletedProcess(["git", *args], code, stdout, "")

        return git, calls

    def run_release(self, environment=None, **options):
        git, calls = self.fake_git(**options)
        with (
            patch.dict(os.environ, dict(self.ENVIRONMENT, **(environment or {}))),
            patch.object(REL, "git", git),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            REL.main()
        return calls

    def test_releases_live_with_kubernetes_contract(self):
        self.assertEqual(REL.RELEASES, ROOT / "kubernetes/workload-releases.json")
        self.assertFalse((ROOT / "foundation/workload-releases.json").exists())
        releases = json.loads(REL.RELEASES.read_text())
        self.assertEqual(sorted(releases), ["0.1.0", "0.2.0"])
        versions = json.loads(BOOT.CHARTS.read_text())["workloadTemplateVersions"]
        self.assertTrue(set(versions) <= set(releases))

    def test_publishes_missing_tags_only(self):
        releases = json.loads(REL.RELEASES.read_text())
        calls = self.run_release(tags={"workload-0.1.0": releases["0.1.0"]})
        pushes = [call for call in calls if call[0] == "push"]
        self.assertEqual(pushes, [["push", "origin", "refs/tags/workload-0.2.0"]])

    def test_rejects_wrong_repository_remote_or_trigger(self):
        cases = {
            "repository": {"environment": {"GITHUB_REPOSITORY": "Framoryx/other"}},
            "fork": {"environment": {"GITHUB_REPOSITORY": "Other/framoryx-platform"}},
            "remote": {"remote": "https://github.com/Framoryx/framoryx-infra-foundation.git"},
            "branch": {"environment": {"GITHUB_REF": "refs/heads/develop"}},
            "event": {"environment": {"GITHUB_EVENT_NAME": "push"}},
        }
        for name, options in cases.items():
            with self.subTest(name):
                with self.assertRaises(SystemExit):
                    calls = self.run_release(**options)
                    self.assertFalse(calls)

    def test_existing_tag_with_other_commit_is_not_overwritten(self):
        with self.assertRaises(SystemExit):
            self.run_release(tags={"workload-0.1.0": "f" * 40})


class WorkflowContractTest(unittest.TestCase):
    def test_ci_has_no_infrastructure_jobs_and_gate_covers_all(self):
        document = workflow("ci.yml")
        jobs = document["jobs"]
        text = (ROOT / ".github/workflows/ci.yml").read_text()
        for forbidden in ["terraform", "cfn-lint", "foundation", "trivyignore", "aws-actions"]:
            self.assertNotIn(forbidden, text)
        self.assertEqual(
            set(jobs["required-checks"]["needs"]), set(jobs) - {"required-checks"}
        )
        self.assertEqual(document["permissions"], {"contents": "read"})
        self.assertIn("test_${suite}.py", text)
        self.assertIn("bundle", text)
        self.assertIn("--severity HIGH,CRITICAL --exit-code 1", text)

    def test_actions_are_pinned_and_checkout_does_not_persist_credentials(self):
        for name in ["ci.yml", "release-workload.yml"]:
            for job_name, job in workflow(name)["jobs"].items():
                for step in job.get("steps", []):
                    if "uses" in step:
                        reference = step["uses"].split("@")[1]
                        self.assertRegex(reference, r"^[0-9a-f]{40}$", job_name)
                    if name == "ci.yml" and step.get("uses", "").startswith(
                        "actions/checkout@"
                    ):
                        self.assertFalse(step["with"]["persist-credentials"])

    def test_release_workflow_is_manual_main_only_without_cloud_access(self):
        document = workflow("release-workload.yml")
        triggers = document.get("on", document.get(True))
        self.assertEqual(list(triggers), ["workflow_dispatch"])
        self.assertEqual(document["permissions"], {"contents": "read"})
        job = document["jobs"]["chart-releases"]
        self.assertEqual(job["permissions"], {"contents": "write"})
        self.assertIn("refs/heads/main", job["if"])
        self.assertIn("Framoryx/framoryx-platform", job["if"])
        text = (ROOT / ".github/workflows/release-workload.yml").read_text()
        for forbidden in ["aws", "secrets.", "id-token", "terraform"]:
            self.assertNotIn(forbidden, text)
        self.assertEqual(
            job["steps"][-1]["run"], "python3 scripts/release-workload.py"
        )

    def test_static_gitops_manifests_do_not_compete_with_bootstrap(self):
        manifests = [
            path
            for path in (ROOT / "gitops").rglob("*")
            if path.suffix in {".yaml", ".yml", ".json"}
        ]
        self.assertEqual(manifests, [])


if __name__ == "__main__":
    unittest.main()
