import argparse
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import cloud


class DeliveryTests(unittest.TestCase):
    def test_deletions_and_replacements_require_explicit_option(self):
        for actions in [["delete"], ["delete", "create"]]:
            plan = {"resource_changes": [{"change": {"actions": actions}}]}
            with self.subTest(actions=actions), self.assertRaises(cloud.CloudError):
                cloud.validate_plan(plan)
            self.assertEqual(cloud.validate_plan(plan, True)["delete"], 1)
        self.assertEqual(
            cloud.validate_plan(
                {"resource_changes": [{"change": {"actions": ["create"]}}]}
            )["create"],
            1,
        )

    def test_download_requires_version_and_checksum(self):
        for version, digest in [("null", "a" * 64), ("id", "invalid")]:
            with (
                patch.object(cloud, "aws") as call,
                self.assertRaises(cloud.CloudError),
            ):
                cloud.download("bucket", "key", version, "unused", digest)
            call.assert_not_called()
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "plan"

            def aws(*args, **kwargs):
                target.write_bytes(b"changed")
                return {}

            with (
                patch.object(cloud, "aws", side_effect=aws),
                self.assertRaises(cloud.CloudError),
            ):
                cloud.download("bucket", "key", "version", target, "0" * 64)

    def test_manifest_requires_current_commit_account_and_foundation(self):
        args = argparse.Namespace(
            manifest_key="plans/123/manifest.json",
            manifest_version="v1",
            manifest_sha256="a" * 64,
        )
        base = {
            "commit": "a" * 40,
            "account": "123456789012",
            "region": "us-east-1",
            "foundation": {"ArtifactBucket": "delivery"},
        }
        config = {"aws_account_id": "123456789012", "aws_region": "us-east-1"}
        for field, value in [
            ("commit", "b" * 40),
            ("account", "999999999999"),
            ("region", "eu-west-1"),
            ("foundation", {"ArtifactBucket": "other"}),
        ]:
            invalid = dict(base, **{field: value})

            def download(bucket, key, version, target, sha):
                Path(target).write_text(json.dumps(invalid))

            with (
                self.subTest(field=field),
                tempfile.TemporaryDirectory() as directory,
                patch.dict(os.environ, {"GITHUB_SHA": "a" * 40}),
                patch.object(cloud, "outputs", return_value=base["foundation"]),
                patch.object(cloud, "download", side_effect=download),
                self.assertRaises(cloud.CloudError),
            ):
                cloud.manifest_download(config, args, directory)

    def test_inventory_requires_repository_region_and_commit(self):
        values = {"aws_account_id": "123456789012", "aws_region": "us-east-1"}
        args = argparse.Namespace(
            inventory_key="plans/123/inventory.json",
            inventory_version="v1",
            inventory_sha256="a" * 64,
        )
        for delta in [
            {"commit": "b" * 40},
            {"repository": "Other/repository"},
            {"config": dict(values, aws_region="eu-west-1")},
        ]:
            invalid = dict(
                {
                    "commit": "a" * 40,
                    "repository": "Framoryx/platform",
                    "config": values,
                },
                **delta,
            )

            def download(bucket, key, version, target, sha):
                Path(target).write_text(json.dumps(invalid))

            with (
                self.subTest(delta=delta),
                tempfile.TemporaryDirectory() as directory,
                patch.dict(
                    os.environ,
                    {"GITHUB_SHA": "a" * 40, "GITHUB_REPOSITORY": "Framoryx/platform"},
                ),
                patch.object(
                    cloud, "outputs", return_value={"ArtifactBucket": "delivery"}
                ),
                patch.object(cloud, "download", side_effect=download),
                self.assertRaises(cloud.CloudError),
            ):
                cloud.inventory_download(values, args, directory)

    def test_sensitive_plan_is_not_uploaded_as_github_artifact(self):
        source = (
            Path(__file__).parents[1] / ".github/workflows/provision-hml.yml"
        ).read_text()
        self.assertNotIn("upload-artifact", source)
        self.assertNotIn("pull_request_target", source)
        self.assertIn("cancel-in-progress: false", source)
        self.assertNotIn("environment:", source)


if __name__ == "__main__":
    unittest.main()
