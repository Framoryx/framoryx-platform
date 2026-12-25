import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import platform_cloud as cloud


class ConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(
            os.environ,
            {
                "AWS_ACCOUNT_ID": "123456789012",
                "AWS_REGION": "us-east-1",
                "FRAMORYX_HML_CONFIG_JSON": "{}",
            },
            clear=True,
        )
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_cluster_count_builds_stable_private_names_without_service_catalog(self):
        values = cloud.config("2")
        self.assertEqual(list(values["clusters"]), ["hml-1", "hml-2"])
        self.assertEqual(values["ecr_repositories"], [])
        self.assertNotIn("public_access_cidrs", values["clusters"]["hml-1"])
        self.assertNotEqual(
            values["artifact_bucket_names"]["originals"],
            values["artifact_bucket_names"]["archives"],
        )

    def test_invalid_operator_configurations_fail_before_aws(self):
        cases = [
            {"unknown": "value"},
            {"name_prefix": "../unsafe"},
            {"clusters": {"hml-1": []}},
            {
                "clusters": {
                    "hml-1": {"node_pools": {}, "public_access_cidrs": ["0.0.0.0/0"]}
                }
            },
            {"ecr_repositories": ""},
            {"ecr_repositories": ["other-service"]},
            {"workload_identities": []},
            {"admin_principal_arns": ["arn:aws:iam::999999999999:role/other"]},
        ]
        for value in cases:
            with (
                self.subTest(value=value),
                patch.dict(os.environ, {"FRAMORYX_HML_CONFIG_JSON": json.dumps(value)}),
                self.assertRaises(cloud.CloudError),
            ):
                cloud.config("1")
        with self.assertRaises(cloud.CloudError):
            cloud.config("0")
        with (
            patch.dict(os.environ, {"AWS_ACCOUNT_ID": "000000000000"}),
            self.assertRaises(cloud.CloudError),
        ):
            cloud.config("1")

    def test_cloud_endpoint_rejects_http_redirect_targets_and_credentials(self):
        for value in [
            "http://stack.grafana.net",
            "https://attacker.example",
            "https://stack.grafana.net.attacker.example",
            "https://user:password@stack.grafana.net",
            "https://stack.grafana.net?token=value",
        ]:
            with self.subTest(url=value), self.assertRaises(cloud.CloudError):
                cloud.cloud_url(value, "stack")
        self.assertEqual(
            cloud.cloud_url("https://otlp.grafana.net/otlp/", "otlp"),
            "https://otlp.grafana.net/otlp",
        )

    def test_mutations_require_exact_manual_main_confirmation(self):
        for event, ref, confirmation in [
            ("pull_request", "refs/heads/main", "APLICAR HML"),
            ("workflow_dispatch", "refs/heads/feature", "APLICAR HML"),
            ("workflow_dispatch", "refs/heads/main", "yes"),
        ]:
            with (
                self.subTest(event=event, ref=ref),
                patch.dict(os.environ, {"GITHUB_EVENT_NAME": event, "GITHUB_REF": ref}),
                self.assertRaises(cloud.CloudError),
            ):
                cloud.authorize_mutation(confirmation)
        with patch.dict(
            os.environ,
            {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main"},
        ):
            cloud.authorize_mutation("APLICAR HML")

    def test_account_mismatch_stops_preflight(self):
        with (
            patch.object(
                cloud, "aws", return_value={"Account": "999999999999"}
            ) as call,
            self.assertRaises(cloud.CloudError),
        ):
            cloud.preflight(cloud.config("1"))
        self.assertEqual(call.call_count, 1)

    def test_preflight_resolves_region_defaults_and_checks_broker_class_mode(self):
        def aws(service, operation, *args, **kwargs):
            if service == "sts":
                return {"Account": "123456789012"}
            if service == "ec2":
                return {
                    "AvailabilityZones": [
                        {"ZoneName": "us-east-1a"},
                        {"ZoneName": "us-east-1b"},
                    ]
                }
            if operation == "describe-cluster-versions":
                return {
                    "clusterVersions": [
                        {"clusterVersion": "1.35", "defaultVersion": True}
                    ]
                }
            if operation == "describe-addon-versions":
                return {
                    "addons": [
                        {
                            "addonVersions": [
                                {
                                    "addonVersion": "v1.0.0-eksbuild.1",
                                    "architecture": ["amd64"],
                                    "compatibilities": [
                                        {
                                            "clusterVersion": "1.35",
                                            "defaultVersion": True,
                                        }
                                    ],
                                }
                            ]
                        }
                    ]
                }
            if operation == "describe-db-engine-versions":
                return {"DBEngineVersions": [{"EngineVersion": "17.7"}]}
            if operation == "describe-orderable-db-instance-options":
                return {"OrderableDBInstanceOptions": [{"MultiAZCapable": True}]}
            if service == "mq":
                return {
                    "BrokerInstanceOptions": [
                        {
                            "HostInstanceType": "mq.t3.micro",
                            "SupportedDeploymentModes": ["SINGLE_INSTANCE"],
                            "SupportedEngineVersions": ["4.1", "4.2"],
                        }
                    ]
                }
            self.fail(operation)

        with (
            patch.object(cloud, "aws", side_effect=aws),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            values = cloud.preflight(cloud.config("1"))
        self.assertEqual(values["mq_engine_version"], "4.2")
        self.assertEqual(len(values["eks_addon_versions"]), 4)
        self.assertEqual(values["rds_engine_version"], "17.7")

    def test_duplicate_zones_do_not_satisfy_multiaz(self):
        value = cloud.config("1")
        value.update(
            mq_deployment_mode="CLUSTER_MULTI_AZ", availability_zones=["us-east-1a"] * 3
        )
        responses = [
            {"Account": "123456789012"},
            {
                "AvailabilityZones": [
                    {"ZoneName": "us-east-1a"},
                    {"ZoneName": "us-east-1b"},
                    {"ZoneName": "us-east-1c"},
                ]
            },
        ]
        with (
            patch.object(cloud, "aws", side_effect=responses),
            self.assertRaises(cloud.CloudError),
        ):
            cloud.preflight(value)

    def test_secrets_redacted_in_plain_and_base64_forms(self):
        import base64

        token = "token-very-sensitive-test"
        with patch.dict(os.environ, {"GRAFANA_CLOUD_TOKEN": token}):
            clean = cloud.redact(
                token + " " + base64.b64encode(token.encode()).decode()
            )
        self.assertNotIn(token, clean)
        self.assertEqual(clean, "[redigido] [redigido]")


if __name__ == "__main__":
    unittest.main()
