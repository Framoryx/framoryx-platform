import argparse
import copy
import os
from pathlib import Path
import signal
import tempfile
import unittest
from unittest.mock import patch

import yaml
import sys

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import cloud

ROOT = Path(__file__).parents[1]


class WorkflowTests(unittest.TestCase):
    def test_mutating_workflows_are_manual_main_and_serialized(self):
        for filename in ["bootstrap-hml.yml", "provision-hml.yml"]:
            with self.subTest(workflow=filename):
                document = yaml.safe_load(
                    (ROOT / ".github/workflows" / filename).read_text()
                )
                self.assertEqual(set(document["on"]), {"workflow_dispatch"})
                self.assertFalse(document["concurrency"]["cancel-in-progress"])
                self.assertEqual(
                    document["concurrency"]["group"], "framoryx-hml-platform"
                )
                self.assertEqual(
                    document["jobs"]["configuration"]["if"],
                    "github.ref == 'refs/heads/main'",
                )
                for job in document["jobs"].values():
                    self.assertIn("name", job)
                    self.assertGreater(job["timeout-minutes"], 0)
                    self.assertNotIn("environment", job)
                    for step in job["steps"]:
                        if "uses" in step:
                            self.assertRegex(step["uses"], r"@[a-f0-9]{40}$")

    def test_oidc_is_restricted_to_operational_jobs(self):
        document = yaml.safe_load(
            (ROOT / ".github/workflows/provision-hml.yml").read_text()
        )
        self.assertEqual(document["permissions"], {"contents": "read"})
        for name in ["plan", "apply", "credentials", "kubernetes-bootstrap"]:
            job = document["jobs"][name]
            self.assertEqual(job["permissions"]["id-token"], "write")
            self.assertTrue(
                any(
                    step.get("with", {}).get("allowed-account-ids")
                    for step in job["steps"]
                )
            )
        self.assertEqual(
            document["jobs"]["kubernetes-bootstrap"]["strategy"]["max-parallel"], 1
        )
        self.assertIn(
            "matrix.cluster",
            document["jobs"]["kubernetes-bootstrap"]["steps"][-1]["env"][
                "CLUSTER_ALIAS"
            ],
        )

    def test_security_scans_evaluate_optional_resources_and_exception_is_bounded(self):
        document = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())
        self.assertIn(
            "--tf-vars tests/fixtures/hml.variables.json",
            document["jobs"]["security"]["steps"][-1]["run"],
        )
        self.assertIn(
            "--cf-params tests/fixtures/foundation.parameters.json",
            document["jobs"]["foundation-security"]["steps"][-1]["run"],
        )
        exceptions = yaml.safe_load((ROOT / ".trivyignore.yaml").read_text())[
            "misconfigurations"
        ]
        self.assertEqual(len(exceptions), 1)
        self.assertEqual(exceptions[0]["id"], "AVD-AWS-0104")
        self.assertEqual(exceptions[0]["paths"], ["modules/cluster-bootstrap/main.tf"])
        source = (ROOT / "terraform/modules/cluster-bootstrap/main.tf").read_text()
        self.assertEqual(source.count('"0.0.0.0/0"'), 1)
        https = source.split(
            'resource "aws_vpc_security_group_egress_rule" "https" {', 1
        )[1].split("\n}", 1)[0]
        self.assertIn("from_port         = 443", https)
        self.assertIn("to_port           = 443", https)
        self.assertNotIn(
            'resource "aws_vpc_security_group_ingress_rule" "executor"', source
        )

    def test_chart_download_commands_remain_distinct_shell_lines(self):
        document = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())
        run = next(
            step["run"]
            for step in document["jobs"]["chart-tests"]["steps"]
            if step["name"] == "Obter charts oficiais com checksum conferido"
        )
        downloads = [
            line for line in run.splitlines() if "scripts/fetch-charts.py" in line
        ]
        self.assertEqual(len(downloads), 2)
        self.assertTrue(
            all(line.count("python scripts/fetch-charts.py") == 1 for line in downloads)
        )


class BootstrapLifecycleTests(unittest.TestCase):
    def inventory(self):
        return {
            "config": {
                "clusters": {"hml-1": {}, "hml-2": {}},
                "workload_identities": {
                    "first": {"cluster": "hml-1"},
                    "second": {"cluster": "hml-2"},
                },
            },
            "outputs": {
                "clusters": {"hml-1": {}, "hml-2": {}},
                "bootstrap": {"project_name": "framoryx-hml-bootstrap"},
            },
        }

    def test_each_cluster_receives_only_its_own_inventory(self):
        original = self.inventory()
        before = copy.deepcopy(original)
        result = cloud.cluster_inventory(original, "hml-2")
        self.assertEqual(set(result["config"]["clusters"]), {"hml-2"})
        self.assertEqual(set(result["outputs"]["clusters"]), {"hml-2"})
        self.assertEqual(set(result["config"]["workload_identities"]), {"second"})
        self.assertEqual(original, before)
        with self.assertRaises(cloud.CloudError):
            cloud.cluster_inventory(original, "unknown")

    def bootstrap(self, response):
        calls = []

        def aws(service, operation, *args, **kwargs):
            calls.append((service, operation, args))
            if operation == "start-build":
                return {"build": {"id": "framoryx-hml-bootstrap:owned"}}
            if operation == "batch-get-builds":
                if isinstance(response, BaseException):
                    raise response
                return {"builds": [{"buildStatus": response}]}
            if operation == "stop-build":
                return {}
            self.fail(operation)

        args = argparse.Namespace(confirmation="APLICAR HML", cluster_alias="hml-2")
        foundation = {"ArtifactBucket": "delivery", "ArtifactKeyArn": "key"}
        env = {
            "GITHUB_EVENT_NAME": "workflow_dispatch",
            "GITHUB_REF": "refs/heads/main",
            "GITHUB_SHA": "a" * 40,
            "GITHUB_RUN_ID": "123",
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for directory in ["scripts", "observability", "kubernetes", "gitops"]:
                (root / directory).mkdir()
            with (
                patch.dict(os.environ, env),
                patch.object(cloud, "REPOSITORY", root),
                patch.object(
                    cloud,
                    "inventory_download",
                    return_value=(foundation, self.inventory()),
                ),
                patch.object(cloud, "upload", return_value="immutable-version"),
                patch.object(cloud, "aws", side_effect=aws),
                patch.object(cloud.time, "monotonic", return_value=0),
            ):
                if isinstance(response, BaseException):
                    with self.assertRaises(type(response)):
                        cloud.bootstrap({}, args)
                elif response != "SUCCEEDED":
                    with self.assertRaises(cloud.CloudError):
                        cloud.bootstrap({}, args)
                else:
                    cloud.bootstrap({}, args)
        return calls

    def test_interrupted_build_stops_only_its_own_id_and_restores_handlers(self):
        before = {sig: signal.getsignal(sig) for sig in [signal.SIGINT, signal.SIGTERM]}
        calls = self.bootstrap(KeyboardInterrupt())
        stops = [
            args for service, operation, args in calls if operation == "stop-build"
        ]
        self.assertEqual(len(stops), 1)
        self.assertEqual(stops[0][:2], ("--id", "framoryx-hml-bootstrap:owned"))
        self.assertEqual(before, {sig: signal.getsignal(sig) for sig in before})

    def test_terminal_builds_are_not_stopped_again(self):
        for status in ["SUCCEEDED", "FAILED", "TIMED_OUT", "STOPPED"]:
            with self.subTest(status=status):
                self.assertFalse(
                    any(
                        operation == "stop-build"
                        for service, operation, args in self.bootstrap(status)
                    )
                )


if __name__ == "__main__":
    unittest.main()
