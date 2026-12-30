import base64
import copy
from contextlib import contextmanager, redirect_stdout
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
SPEC = importlib.util.spec_from_file_location(
    "bootstrap_kubernetes", ROOT / "scripts/bootstrap-kubernetes.py"
)
BOOT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BOOT)
CloudError = BOOT.CloudError
TOKENS = {
    "GRAFANA_CLOUD_TOKEN": "ingest-test-value-0001",
    "GRAFANA_CLOUD_API_TOKEN": "api-test-value-0002",
    "GITHUB_DISCOVERY_TOKEN": "discovery-test-value-0003",
}
CA = base64.b64encode(
    b"-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n"
).decode()
REGION = "us-east-1"
KUBE_VERSION = "1.35.0"
ALLOY_UID = "4f1c2d3e-0000-4000-8000-000000000001"


def inventory():
    return {
        "schemaVersion": 1,
        "infrastructure": {
            "accountId": "123456789012",
            "region": REGION,
            "namePrefix": "framoryx-hml",
            "source": {
                "repository": "Framoryx/framoryx-infra-foundation",
                "commit": "c" * 40,
            },
        },
        "platform": {"repository": "Framoryx/framoryx-platform", "commit": "a" * 40},
        "clusters": {
            key: {
                "name": "framoryx-hml-" + key,
                "endpoint": "https://ABCDEF%d.gr7.us-east-1.eks.amazonaws.com" % index,
                "certificate_authority_data": CA,
                "node_security_group_id": "sg-0123456789abcdef%d" % index,
            }
            for index, key in enumerate(["hml-1", "hml-2"])
        },
        "namespaces": {
            "hml-1": ["framoryx-hml", "example-hml"],
            "hml-2": ["worker-hml", "framoryx-hml"],
        },
        "grafana": {
            "otlp_url": "https://otlp-gateway-prod-us-east-0.grafana.net/otlp",
            "instance_id": "123",
            "stack_url": "https://example.grafana.net",
        },
    }


def completed(args, stdout=b"", returncode=0):
    return subprocess.CompletedProcess(args, returncode, stdout, b"")


class Recorder:
    def __init__(self, responder=None):
        self.calls = []
        self.responder = responder or (lambda args, data: completed(args))

    def __call__(self, args, *, data=None, timeout=900, check=True):
        self.calls.append(
            {"args": list(args), "data": data, "timeout": timeout, "check": check}
        )
        return self.responder(list(args), data)

    def commands(self, verb):
        return [
            call
            for call in self.calls
            if call["args"][:2] == ["kubectl", verb]
            or call["args"][:2] == ["helm", verb]
        ]


def flatten(value, prefix=""):
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            result.update(flatten(item, prefix + key + "."))
        return result
    return {prefix[:-1]: str(value).lower() if isinstance(value, bool) else str(value)}


def selector_matches(selector, params):
    flat = flatten(params)
    if any(
        flat.get(key) != value for key, value in selector.get("matchLabels", {}).items()
    ):
        return False
    return all(
        flat.get(item["key"]) in item["values"]
        for item in selector.get("matchExpressions", [])
        if item["operator"] == "In"
    )


class Fixture(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict(os.environ, TOKENS)
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.temporary = Path(tempfile.mkdtemp(prefix="framoryx-test-"))
        self.addCleanup(shutil.rmtree, self.temporary, True)
        self.inventory = BOOT.validate_inventory(inventory())
        self.deadline = BOOT.Deadline(3600)

    def cluster(self, index=0):
        return BOOT.Cluster(
            self.inventory["clusters"][index], self.temporary, self.deadline
        )

    def assert_no_tokens(self, payload):
        for value in TOKENS.values():
            self.assertNotIn(value, payload)
            self.assertNotIn(base64.b64encode(value.encode()).decode(), payload)


class InventoryTest(Fixture):
    def test_valid_inventory_maps_namespaces_per_cluster(self):
        clusters = {item["key"]: item for item in self.inventory["clusters"]}
        self.assertEqual(
            clusters["hml-1"]["namespaces"], ["example-hml", "framoryx-hml"]
        )
        self.assertEqual(
            clusters["hml-2"]["namespaces"], ["framoryx-hml", "worker-hml"]
        )
        self.assertEqual(clusters["hml-1"]["name"], "framoryx-hml-hml-1")
        self.assertEqual(self.inventory["owner"], "Framoryx")

    def test_normalized_inventory_keeps_sources_explicit(self):
        self.assertEqual(self.inventory["repository"], "Framoryx/framoryx-platform")
        self.assertEqual(self.inventory["commit"], "a" * 40)
        self.assertEqual(
            self.inventory["infrastructure"],
            {"repository": "Framoryx/framoryx-infra-foundation", "commit": "c" * 40},
        )
        self.assertEqual(
            self.inventory["config"],
            {
                "aws_account_id": "123456789012",
                "aws_region": REGION,
                "name_prefix": "framoryx-hml",
            },
        )
        self.assertNotIn("workload_identities", json.dumps(self.inventory))

    def test_datasource_uids_are_optional_and_restricted(self):
        document = inventory()
        document["grafana"]["datasource_uids"] = {"metrics": "prom_1", "logs": "loki-1"}
        self.assertEqual(
            BOOT.validate_inventory(document)["grafana"]["datasource_uids"],
            {"metrics": "prom_1", "logs": "loki-1"},
        )
        self.assertEqual(self.inventory["grafana"]["datasource_uids"], {})

    def test_rejects_untrusted_inventory(self):
        cluster = lambda doc: doc["clusters"]["hml-1"]
        mutations = {
            "name": lambda doc: cluster(doc).update(name="other-cluster"),
            "http": lambda doc: cluster(doc).update(
                endpoint="http://abc.gr7.us-east-1.eks.amazonaws.com"
            ),
            "region": lambda doc: cluster(doc).update(
                endpoint="https://abc.gr7.us-west-2.eks.amazonaws.com"
            ),
            "host": lambda doc: cluster(doc).update(endpoint="https://evil.example.com"),
            "path": lambda doc: cluster(doc).update(
                endpoint="https://abc.gr7.us-east-1.eks.amazonaws.com/x"
            ),
            "ca": lambda doc: cluster(doc).update(
                certificate_authority_data="bm90LWEtY2VydA=="
            ),
            "security-group": lambda doc: cluster(doc).update(
                node_security_group_id="sg-1"
            ),
            "cluster-field": lambda doc: cluster(doc).update(token="x"),
            "missing-field": lambda doc: cluster(doc).pop("node_security_group_id"),
            "extra-cluster": lambda doc: doc["clusters"].update(
                {"hml-9": copy.deepcopy(cluster(doc))}
            ),
            "extra-namespaces": lambda doc: doc["namespaces"].update(
                {"hml-9": ["framoryx-hml"]}
            ),
            "empty-clusters": lambda doc: (
                doc.update(clusters={}),
                doc.update(namespaces={}),
            ),
            "empty-namespaces": lambda doc: doc["namespaces"].update({"hml-1": []}),
            "namespace-type": lambda doc: doc["namespaces"].update(
                {"hml-1": "framoryx-hml"}
            ),
            "duplicate": lambda doc: doc["namespaces"].update(
                {"hml-1": ["framoryx-hml", "framoryx-hml"]}
            ),
            "invalid-namespace": lambda doc: doc["namespaces"].update(
                {"hml-1": ["Framoryx_HML"]}
            ),
            "alias": lambda doc: (
                doc["clusters"].update(
                    {"HML;1": dict(cluster(doc), name="framoryx-hml-HML;1")}
                ),
                doc["namespaces"].update({"HML;1": ["framoryx-hml"]}),
            ),
            "otlp": lambda doc: doc["grafana"].update(
                otlp_url="https://evil.example.com/otlp"
            ),
            "stack": lambda doc: doc["grafana"].update(
                stack_url="http://example.grafana.net"
            ),
            "instance": lambda doc: doc["grafana"].update(instance_id="12a"),
            "datasource": lambda doc: doc["grafana"].update(
                datasource_uids={"profiles": "x"}
            ),
            "datasource-value": lambda doc: doc["grafana"].update(
                datasource_uids={"metrics": "a/b"}
            ),
            "grafana-field": lambda doc: doc["grafana"].update(token="x"),
            "commit": lambda doc: doc["platform"].update(commit="HEAD"),
            "source-commit": lambda doc: doc["infrastructure"]["source"].update(
                commit="A" * 40
            ),
            "platform-repository": lambda doc: doc["platform"].update(
                repository="Framoryx/other-platform"
            ),
            "platform-owner": lambda doc: doc["platform"].update(
                repository="Other/framoryx-platform"
            ),
            "source-repository": lambda doc: doc["infrastructure"]["source"].update(
                repository="Framoryx/framoryx-infra-services"
            ),
            "account": lambda doc: doc["infrastructure"].update(accountId="12345"),
            "prefix": lambda doc: doc["infrastructure"].update(namePrefix="X"),
            "aws-region": lambda doc: doc["infrastructure"].update(region="mars"),
            "infrastructure-field": lambda doc: doc["infrastructure"].update(
                clusters={}
            ),
            "schema": lambda doc: doc.update(schemaVersion=2),
            "schema-bool": lambda doc: doc.update(schemaVersion=True),
            "schema-string": lambda doc: doc.update(schemaVersion="1"),
            "legacy-config": lambda doc: doc.update(
                config={"workload_identities": {}}
            ),
            "missing": lambda doc: doc.pop("grafana"),
            "type": lambda doc: doc.update(clusters=["hml-1"]),
        }
        for namespace in sorted(BOOT.RESERVED_NAMESPACES):
            mutations["reserved-" + namespace] = (
                lambda doc, value=namespace: doc["namespaces"]["hml-1"].append(value)
            )
        for name, mutate in mutations.items():
            with self.subTest(name):
                document = inventory()
                mutate(document)
                with self.assertRaises(CloudError):
                    BOOT.validate_inventory(document)

    def test_schema_matches_validator_contract(self):
        schema = json.loads(BOOT.INVENTORY_SCHEMA.read_text())
        properties = schema["properties"]
        self.assertEqual(schema["required"], BOOT.INVENTORY_KEYS)
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(properties["schemaVersion"], {"const": BOOT.SCHEMA_VERSION})
        infrastructure = properties["infrastructure"]["properties"]
        self.assertEqual(
            infrastructure["source"]["properties"]["repository"]["const"],
            BOOT.INFRASTRUCTURE_REPOSITORY,
        )
        self.assertEqual(
            properties["platform"]["properties"]["repository"]["const"],
            BOOT.PLATFORM_REPOSITORY,
        )
        patterns = {
            BOOT.ACCOUNT_PATTERN: infrastructure["accountId"]["pattern"],
            BOOT.REGION_PATTERN: infrastructure["region"]["pattern"],
            BOOT.PREFIX_PATTERN: infrastructure["namePrefix"]["pattern"],
            BOOT.COMMIT_PATTERN: schema["$defs"]["commit"]["pattern"],
            BOOT.NAME_PATTERN: schema["$defs"]["alias"]["pattern"],
            BOOT.DATASOURCE_PATTERN: schema["$defs"]["datasourceUid"]["pattern"],
            BOOT.INSTANCE_PATTERN: properties["grafana"]["properties"]["instance_id"][
                "pattern"
            ],
            BOOT.SECURITY_GROUP_PATTERN: properties["clusters"][
                "additionalProperties"
            ]["properties"]["node_security_group_id"]["pattern"],
            BOOT.NAMESPACE_PATTERN: properties["namespaces"]["additionalProperties"][
                "items"
            ]["pattern"],
        }
        for expected, pattern in patterns.items():
            self.assertEqual(pattern, "^" + expected + "$")
        self.assertEqual(
            set(
                properties["namespaces"]["additionalProperties"]["items"]["not"]["enum"]
            ),
            BOOT.RESERVED_NAMESPACES,
        )
        self.assertEqual(
            set(
                properties["clusters"]["additionalProperties"]["required"]
            ),
            set(inventory()["clusters"]["hml-1"]),
        )
        self.assertEqual(
            set(properties["grafana"]["required"]), set(inventory()["grafana"])
        )


class SecretTest(Fixture):
    def test_secret_manifest_uses_binary_data_only(self):
        manifest = BOOT.secret_manifest(
            "grafana-cloud", "observability", {"token": "x-value"}
        )
        self.assertNotIn("stringData", manifest)
        self.assertEqual(
            base64.b64decode(manifest["data"]["token"]).decode(), "x-value"
        )

    def test_argocd_secrets_travel_only_through_stdin_with_server_side_apply(self):
        recorder = Recorder(
            lambda args, data: completed(
                args, b"deployment.apps/x\nhttproutes.gateway.networking.k8s.io\n"
            )
        )
        with patch.object(BOOT, "run", recorder):
            BOOT.install_argocd(
                self.cluster(),
                self.inventory,
                self.temporary / "argo-cd.tgz",
                self.temporary,
                ["0.2.0"],
                TOKENS,
            )
        for call in recorder.calls:
            self.assert_no_tokens(" ".join(call["args"]))
        secret_calls = [
            call
            for call in recorder.calls
            if call["data"] and b'"kind": "Secret"' in call["data"]
        ]
        self.assertEqual(len(secret_calls), 2)
        for call in secret_calls:
            self.assertIn("--server-side", call["args"])
            self.assertEqual(call["args"][call["args"].index("-f") + 1], "-")
        documents = [json.loads(call["data"]) for call in secret_calls]
        self.assertEqual(
            documents[0]["metadata"]["labels"]["argocd.argoproj.io/secret-type"],
            "scm-creds",
        )
        self.assertEqual(
            documents[1]["metadata"]["labels"]["argocd.argoproj.io/secret-type"],
            "repo-creds",
        )
        self.assertEqual(
            base64.b64decode(documents[1]["data"]["url"]).decode(),
            "https://github.com/Framoryx",
        )
        for path in self.temporary.rglob("*"):
            if path.is_file():
                self.assert_no_tokens(path.read_text())
                self.assertEqual(path.stat().st_mode & 0o077, 0)

    def test_observability_values_never_contain_tokens(self):
        rendered = BOOT.observability_values(
            BOOT.OBSERVABILITY_VALUES.read_text(),
            "framoryx-hml-hml-1",
            self.inventory["grafana"]["otlp_url"],
        )
        self.assert_no_tokens(rendered)
        document = yaml.safe_load(rendered)
        self.assertEqual(document["cluster"]["name"], "framoryx-hml-hml-1")
        self.assertEqual(
            document["destinations"]["grafanaCloud"]["url"],
            "https://otlp-gateway-prod-us-east-0.grafana.net/otlp",
        )
        self.assertEqual(
            document["collectors"]["collector"]["extraService"]["fullname"],
            "framoryx-otlp",
        )
        with self.assertRaises(CloudError):
            BOOT.observability_values(
                "url: ${GRAFANA_CLOUD_OTLP_URL}\nx: ${OTHER}",
                "framoryx-hml-hml-1",
                self.inventory["grafana"]["otlp_url"],
            )
        with self.assertRaises(CloudError):
            BOOT.observability_values(
                "cluster: ${CLUSTER_NAME}",
                "bad\nname",
                self.inventory["grafana"]["otlp_url"],
            )

    def test_failures_do_not_print_tokens(self):
        path = self.temporary / "inventory.json"
        document = inventory()
        document["grafana"]["instance_id"] = TOKENS["GRAFANA_CLOUD_TOKEN"]
        path.write_text(json.dumps(document))
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(BOOT.main(["--inventory", str(path)]), 1)
        self.assert_no_tokens(output.getvalue())
        self.assertIn("platform.kubernetes.bootstrap.failed", output.getvalue())

    def test_missing_secret_variable_aborts_before_cloud_calls(self):
        path = self.temporary / "inventory.json"
        path.write_text(json.dumps(inventory()))
        with (
            patch.dict(os.environ, {"GITHUB_DISCOVERY_TOKEN": ""}),
            patch.object(BOOT, "account_check") as account,
            patch.object(BOOT, "run") as runner,
        ):
            with self.assertRaises(CloudError):
                BOOT.bootstrap(path, self.deadline)
        account.assert_not_called()
        runner.assert_not_called()


class GitOpsTest(Fixture):
    def test_project_allows_only_local_alias_and_known_namespaces(self):
        for spec in self.inventory["clusters"]:
            project = BOOT.project_manifest(spec, "Framoryx", BOOT.BASE_KINDS)["spec"]
            self.assertEqual(
                {item["name"] for item in project["destinations"]}, {spec["key"]}
            )
            self.assertEqual(
                sorted(item["namespace"] for item in project["destinations"]),
                spec["namespaces"],
            )
            self.assertNotIn("*", json.dumps(project["destinations"]))
            self.assertEqual(project["clusterResourceWhitelist"], [])
            self.assertEqual(
                project["clusterResourceBlacklist"], [{"group": "*", "kind": "*"}]
            )
            self.assertEqual(project["sourceRepos"], ["https://github.com/Framoryx/*"])
            self.assertNotIn(
                "Secret",
                {item["kind"] for item in project["namespaceResourceWhitelist"]},
            )

    def test_optional_kinds_follow_cluster_api(self):
        with patch.object(
            BOOT,
            "run",
            Recorder(
                lambda args, data: completed(args, b"deployments.apps\nservices\n")
            ),
        ):
            self.assertEqual(BOOT.namespaced_kinds(self.cluster()), BOOT.BASE_KINDS)
        with patch.object(
            BOOT,
            "run",
            Recorder(
                lambda args, data: completed(
                    args, b"httproutes.gateway.networking.k8s.io\n"
                )
            ),
        ):
            self.assertIn(
                ("gateway.networking.k8s.io", "HTTPRoute"),
                BOOT.namespaced_kinds(self.cluster()),
            )

    def test_applicationset_reconciles_only_local_enabled_deployments(self):
        configs = {
            name: yaml.safe_load((ROOT / "examples" / name / "config.yaml").read_text())
            for name in ["api", "worker"]
        }
        local = BOOT.applicationset_manifest(
            self.inventory["clusters"][0],
            "Framoryx",
            "Framoryx/framoryx-platform",
            ["0.2.0"],
        )
        remote = BOOT.applicationset_manifest(
            self.inventory["clusters"][1],
            "Framoryx",
            "Framoryx/framoryx-platform",
            ["0.2.0"],
        )
        params = dict(
            configs["api"],
            url="https://github.com/Framoryx/sample-api.git",
            sha="b" * 40,
            repository="sample-api",
        )
        self.assertTrue(
            selector_matches(local["spec"]["generators"][0]["selector"], params)
        )
        self.assertFalse(
            selector_matches(remote["spec"]["generators"][0]["selector"], params)
        )
        disabled = copy.deepcopy(params)
        disabled["deployment"]["enabled"] = False
        self.assertFalse(
            selector_matches(local["spec"]["generators"][0]["selector"], disabled)
        )
        foreign_namespace = copy.deepcopy(params)
        foreign_namespace["deployment"]["namespace"] = "kube-system"
        self.assertFalse(
            selector_matches(
                local["spec"]["generators"][0]["selector"], foreign_namespace
            )
        )
        unsupported = copy.deepcopy(params)
        unsupported["template"]["version"] = "9.9.9"
        self.assertFalse(
            selector_matches(local["spec"]["generators"][0]["selector"], unsupported)
        )

    def test_applicationset_has_no_automation_and_pins_sources(self):
        spec = BOOT.applicationset_manifest(
            self.inventory["clusters"][0],
            "Framoryx",
            "Framoryx/framoryx-platform",
            ["0.2.0"],
        )["spec"]
        template = spec["template"]["spec"]
        self.assertNotIn("automated", json.dumps(spec))
        self.assertEqual(
            spec["syncPolicy"],
            {"preserveResourcesOnDeletion": True, "applicationsSync": "create-update"},
        )
        self.assertEqual(template["destination"]["name"], "hml-1")
        self.assertEqual(template["project"], "framoryx-hml")
        self.assertEqual(
            template["sources"][0]["repoURL"],
            "https://github.com/Framoryx/framoryx-platform.git",
        )
        self.assertEqual(
            template["sources"][0]["targetRevision"], "workload-{{ .template.version }}"
        )
        self.assertEqual(template["sources"][1]["targetRevision"], "{{ .sha }}")
        provider = spec["generators"][0]["matrix"]["generators"][0]["scmProvider"]
        self.assertEqual(provider["github"]["organization"], "Framoryx")
        self.assertNotIn("api", provider["github"])
        self.assertEqual(
            provider["github"]["tokenRef"],
            {"secretName": "github-discovery", "key": "token"},
        )
        self.assertEqual(
            provider["filters"],
            [{"labelMatch": "^framoryx-deploy$", "pathsExist": ["deploy/config.yaml"]}],
        )
        self.assertNotIn("sample", json.dumps(spec))

    def test_supported_template_versions_match_published_releases(self):
        chart = yaml.safe_load((ROOT / "charts/workload/Chart.yaml").read_text())
        versions = json.loads(BOOT.CHARTS.read_text())["workloadTemplateVersions"]
        self.assertEqual(versions, ["0.1.0", "0.2.0"])
        self.assertIn(chart["version"], versions)
        releases = json.loads((ROOT / "kubernetes/workload-releases.json").read_text())
        self.assertTrue(set(versions) <= set(releases))
        selector = BOOT.applicationset_manifest(
            self.inventory["clusters"][0],
            "Framoryx",
            "Framoryx/framoryx-platform",
            versions,
        )["spec"]["generators"][0]["selector"]
        for version in versions:
            params = {
                "deployment": {
                    "enabled": True,
                    "cluster": "hml-1",
                    "namespace": "example-hml",
                },
                "template": {"version": version},
            }
            self.assertTrue(selector_matches(selector, params), version)

    def test_local_cluster_registration_has_no_credentials(self):
        values = BOOT.argocd_values(self.inventory["clusters"][0])
        credential = values["configs"]["clusterCredentials"]["hml-1"]
        self.assertEqual(credential["server"], "https://kubernetes.default.svc")
        self.assertEqual(credential["namespaces"], "example-hml,framoryx-hml")
        self.assertEqual(credential["config"], {"tlsClientConfig": {"insecure": False}})
        self.assertNotIn("clusterResources", credential)
        self.assertEqual(list(values["configs"]["clusterCredentials"]), ["hml-1"])

    def test_static_argocd_values_are_private_and_restrictive(self):
        values = yaml.safe_load(BOOT.ARGOCD_VALUES.read_text())
        self.assertEqual(values["server"]["service"]["type"], "ClusterIP")
        self.assertFalse(values["server"]["ingress"]["enabled"])
        self.assertFalse(values["configs"]["cm"]["admin.enabled"])
        self.assertFalse(values["configs"]["cm"]["users.anonymous.enabled"])
        params = values["configs"]["params"]
        self.assertEqual(
            params["applicationsetcontroller.allowed.scm.providers"],
            "https://api.github.com",
        )
        self.assertTrue(params["applicationsetcontroller.enable.tokenref.strict.mode"])
        self.assertEqual(params["applicationsetcontroller.policy"], "create-update")
        self.assertFalse(params["applicationsetcontroller.enable.policy.override"])
        self.assertFalse(params["server.insecure"])
        self.assertFalse(values["dex"]["enabled"])
        for component in [
            "controller",
            "repoServer",
            "server",
            "applicationSet",
            "redis",
        ]:
            self.assertIn("limits", values[component]["resources"])


class TransportSecurityTest(Fixture):
    def test_download_requires_https_allowlisted_host_and_pinned_hash(self):
        for url, digest in [
            ("http://get.helm.sh/helm.tgz", "a" * 64),
            ("https://example.com/helm.tgz", "a" * 64),
            ("https://get.helm.sh/helm.tgz", "latest"),
        ]:
            with self.subTest(url=url), self.assertRaises(CloudError):
                BOOT.download(url, digest, self.temporary / "never", opener=object())

    def test_download_discards_mismatched_artifact(self):
        payload = b"pinned-content"

        class Opener:
            def open(self, request, timeout):
                return io.BytesIO(payload)

        target = self.temporary / "artifact"
        with self.assertRaises(CloudError):
            BOOT.download(
                "https://get.helm.sh/x.tgz", "b" * 64, target, opener=Opener()
            )
        self.assertFalse(target.exists())
        BOOT.download(
            "https://get.helm.sh/x.tgz",
            hashlib.sha256(payload).hexdigest(),
            target,
            opener=Opener(),
        )
        self.assertEqual(target.read_bytes(), payload)

    def test_redirect_must_stay_on_https_allowlist(self):
        handler = BOOT.HttpsOnlyRedirect()
        with self.assertRaises(CloudError):
            handler.redirect_request(
                None, None, 302, "Found", {}, "http://objects.githubusercontent.com/x"
            )
        with self.assertRaises(CloudError):
            handler.redirect_request(
                None, None, 302, "Found", {}, "https://attacker.example/x"
            )

    def test_tools_are_pinned_and_require_linux(self):
        manifest = json.loads(BOOT.CHARTS.read_text())
        self.assertEqual(manifest["tools"]["helm"]["version"], "3.19.0")
        self.assertIn(
            "a7f81ce08007091b86d8bd696eb4d86b8d0f2e1b9f6c714be62f82f96a594496",
            (ROOT / "scripts/install-helm.sh").read_text(),
        )
        self.assertEqual(
            manifest["tools"]["helm"]["sha256"],
            "a7f81ce08007091b86d8bd696eb4d86b8d0f2e1b9f6c714be62f82f96a594496",
        )
        self.assertEqual(
            manifest["tools"]["kubectl"]["url"],
            "https://dl.k8s.io/release/v1.36.1/bin/linux/amd64/kubectl",
        )
        for item in list(manifest["tools"].values()) + list(
            manifest["artifacts"].values()
        ):
            self.assertTrue(item["url"].startswith("https://"))
            self.assertNotIn("latest", item["url"])
            self.assertRegex(item["sha256"], r"^[0-9a-f]{64}$")
        with (
            patch.object(BOOT.platform, "system", return_value="Darwin"),
            self.assertRaises(CloudError),
        ):
            BOOT.install_tools(manifest, self.temporary / "bin", fetch=None)

    def test_install_tools_extracts_only_verified_binaries(self):
        manifest = json.loads(BOOT.CHARTS.read_text())
        fetched = []

        def fetch(url, digest, target):
            fetched.append((url, digest))
            if target.name == "helm.tar.gz":
                source = self.temporary / "helm-source"
                source.write_bytes(b"#!/bin/sh\n")
                with tarfile.open(target, "w:gz") as archive:
                    archive.add(source, arcname="linux-amd64/helm")
            else:
                target.write_bytes(b"kubectl")
            return target

        with (
            patch.object(BOOT.platform, "system", return_value="Linux"),
            patch.object(BOOT.platform, "machine", return_value="x86_64"),
            patch.dict(os.environ, {"PATH": "/usr/bin"}),
        ):
            BOOT.install_tools(manifest, self.temporary / "bin", fetch=fetch)
            self.assertTrue(os.environ["PATH"].startswith(str(self.temporary / "bin")))
        self.assertEqual(
            sorted(path.name for path in (self.temporary / "bin").iterdir()),
            ["helm", "kubectl"],
        )
        self.assertEqual(
            [digest for _, digest in fetched],
            [
                manifest["tools"]["helm"]["sha256"],
                manifest["tools"]["kubectl"]["sha256"],
            ],
        )

    def kubeconfig(self, cluster, **changes):
        changes = {
            "cluster": changes.get("target", {}),
            "user": changes.get("user", {}),
        }
        user = {
            "exec": {
                "apiVersion": "client.authentication.k8s.io/v1beta1",
                "command": "aws",
                "args": [
                    "--region",
                    REGION,
                    "eks",
                    "get-token",
                    "--cluster-name",
                    cluster.name,
                    "--output",
                    "json",
                ],
            }
        }
        target = {
            "server": cluster.spec["endpoint"],
            "certificate-authority-data": cluster.spec["certificate"],
        }
        target.update(changes.get("cluster", {}))
        user.update(changes.get("user", {}))
        return {
            "contexts": [
                {
                    "name": cluster.key,
                    "context": {"cluster": "arn", "user": cluster.key},
                }
            ],
            "clusters": [{"name": "arn", "cluster": target}],
            "users": [{"name": cluster.key, "user": user}],
        }

    def test_kubeconfig_must_match_inventory_and_aws_token_exec(self):
        cluster = self.cluster()
        BOOT.verify_kubeconfig(self.kubeconfig(cluster), cluster, REGION)
        invalid = [
            self.kubeconfig(cluster, target={"insecure-skip-tls-verify": True}),
            self.kubeconfig(
                cluster,
                target={"server": "https://other.gr7.us-east-1.eks.amazonaws.com"},
            ),
            self.kubeconfig(cluster, target={"certificate-authority-data": "eA=="}),
            self.kubeconfig(cluster, user={"token": "static"}),
            self.kubeconfig(
                cluster, user={"exec": {"command": "sh", "args": ["-c", "id"]}}
            ),
            self.kubeconfig(
                cluster,
                user={
                    "exec": {
                        "command": "aws",
                        "args": ["eks", "get-token", "--cluster-name", "other"],
                        "env": [{"name": "AWS_PROFILE", "value": "x"}],
                    }
                },
            ),
            {"contexts": []},
        ]
        for document in invalid:
            with self.subTest(document=document), self.assertRaises(CloudError):
                BOOT.verify_kubeconfig(document, cluster, REGION)

    def test_kubeconfig_is_dedicated_and_aliased(self):
        cluster = self.cluster()

        def respond(args, data):
            if args[:2] == ["aws", "eks"]:
                cluster.kubeconfig.write_text("{}")
            if args[1:3] == ["config", "view"]:
                return completed(args, json.dumps(self.kubeconfig(cluster)).encode())
            return completed(args)

        recorder = Recorder(respond)
        with patch.object(BOOT, "run", recorder):
            BOOT.prepare_kubeconfig(cluster, REGION)
        self.assertEqual(
            recorder.calls[0]["args"],
            [
                "aws",
                "eks",
                "update-kubeconfig",
                "--name",
                "framoryx-hml-hml-1",
                "--region",
                REGION,
                "--kubeconfig",
                str(cluster.kubeconfig),
                "--alias",
                "hml-1",
                "--user-alias",
                "hml-1",
            ],
        )
        for call in recorder.calls[1:]:
            self.assertEqual(
                call["args"][-4:],
                ["--kubeconfig", str(cluster.kubeconfig), "--context", "hml-1"],
            )
            self.assertNotIn("--insecure-skip-tls-verify", call["args"])

    def test_metrics_server_keeps_kubelet_tls(self):
        manifest = self.temporary / "components.yaml"
        manifest.write_text("args:\n- --kubelet-insecure-tls\n")
        with (
            patch.object(BOOT, "run", Recorder()) as recorder,
            self.assertRaises(CloudError),
        ):
            BOOT.install_metrics_server(self.cluster(), manifest)
        self.assertEqual(recorder.calls, [])
        manifest.write_text("args:\n- --secure-port=10250\n")
        recorder = Recorder()
        with patch.object(BOOT, "run", recorder):
            BOOT.install_metrics_server(self.cluster(), manifest)
        self.assertIn("--server-side", recorder.calls[0]["args"])
        self.assertIn("apiservice/v1beta1.metrics.k8s.io", recorder.calls[2]["args"])
        self.assertTrue(all(call["timeout"] <= 330 for call in recorder.calls))


class ObservabilityTest(Fixture):
    def chart(self):
        source = self.temporary / "source"
        for path in [
            "k8s-monitoring/charts/alloy-operator/charts/alloy-crd/crds/alloy.yaml",
            "k8s-monitoring/charts/alloy-operator/charts/podlogs-crd/crds/podlogs.yaml",
            "k8s-monitoring/templates/alloy.yaml",
        ]:
            (source / path).parent.mkdir(parents=True, exist_ok=True)
            (source / path).write_text("kind: Example\n")
        archive = self.temporary / "k8s-monitoring.tgz"
        with tarfile.open(archive, "w:gz") as target:
            target.add(source / "k8s-monitoring", arcname="k8s-monitoring")
        return archive

    def workloads_document(self):
        def item(kind, name, owners, labels=None):
            return {
                "kind": kind,
                "metadata": {
                    "name": name,
                    "labels": labels or {},
                    "ownerReferences": owners,
                },
            }

        owned = [
            {
                "apiVersion": "collectors.grafana.com/v1alpha1",
                "kind": "Alloy",
                "name": BOOT.COLLECTOR_INSTANCE,
                "uid": ALLOY_UID,
                "controller": True,
            }
        ]
        label = {"app.kubernetes.io/instance": BOOT.COLLECTOR_INSTANCE}
        return {
            "items": [
                item("Deployment", BOOT.COLLECTOR_INSTANCE, owned, label),
                item("Deployment", "unrelated-same-label", [], label),
                item(
                    "Deployment",
                    "stale-owner",
                    [dict(owned[0], uid="other-uid")],
                    label,
                ),
                item(
                    "Deployment",
                    "non-controller",
                    [dict(owned[0], controller=False)],
                    label,
                ),
                item("Deployment", "framoryx-observability-alloy-operator", []),
                item("Deployment", "framoryx-observability-kube-state-metrics", []),
                item("DaemonSet", "framoryx-observability-node-exporter", []),
            ]
        }

    def responder(self, existing_token=None, alloy_after=0):
        attempts = {"alloy": 0}

        def respond(args, data):
            if args[1:3] == ["get", "secret"]:
                if existing_token is None:
                    return completed(args, b"", 1)
                return completed(
                    args,
                    json.dumps(
                        {
                            "data": {
                                "instance-id": base64.b64encode(b"123").decode(),
                                "token": base64.b64encode(
                                    existing_token.encode()
                                ).decode(),
                            }
                        }
                    ).encode(),
                )
            if args[1] == "apply" and "--force-conflicts" in args:
                return completed(
                    args,
                    b"customresourcedefinition.apiextensions.k8s.io/alloys.collectors.grafana.com\n",
                )
            if args[1:3] == ["get", BOOT.COLLECTOR_RESOURCE]:
                attempts["alloy"] += 1
                if attempts["alloy"] <= alloy_after:
                    return completed(args, b"", 1)
                return completed(
                    args,
                    json.dumps(
                        {
                            "kind": "Alloy",
                            "metadata": {
                                "name": BOOT.COLLECTOR_INSTANCE,
                                "uid": ALLOY_UID,
                            },
                        }
                    ).encode(),
                )
            if args[1:3] == ["get", "deployment,statefulset,daemonset"]:
                if args[args.index("-o") + 1] == "json":
                    return completed(
                        args, json.dumps(self.workloads_document()).encode()
                    )
                return completed(
                    args,
                    "\n".join(
                        BOOT.WORKLOAD_RESOURCES[item["kind"]]
                        + "/"
                        + item["metadata"]["name"]
                        for item in self.workloads_document()["items"]
                    ).encode(),
                )
            return completed(args)

        return respond, attempts

    def install(self, existing_token):
        respond, _ = self.responder(existing_token)
        recorder = Recorder(respond)
        with patch.object(BOOT, "run", recorder):
            BOOT.install_observability(
                self.cluster(), self.inventory, self.chart(), self.temporary, TOKENS
            )
        return recorder

    def test_crds_are_established_before_chart_install_with_skip_crds(self):
        recorder = self.install(None)
        order = [" ".join(call["args"][:3]) for call in recorder.calls]
        wait_index = next(
            i
            for i, call in enumerate(recorder.calls)
            if call["args"][:2] == ["kubectl", "wait"]
        )
        helm_index = next(
            i for i, call in enumerate(recorder.calls) if call["args"][0] == "helm"
        )
        self.assertLess(wait_index, helm_index, order)
        self.assertIn("--for=condition=Established", recorder.calls[wait_index]["args"])
        helm = recorder.calls[helm_index]["args"]
        self.assertIn("--skip-crds", helm)
        self.assertIn("--wait", helm)
        self.assertEqual(
            helm[1:6],
            [
                "upgrade",
                "--install",
                "framoryx-observability",
                str(self.temporary / "k8s-monitoring.tgz"),
                "--namespace",
            ],
        )
        self.assertEqual(
            len(
                [call for call in recorder.calls if "--force-conflicts" in call["args"]]
            ),
            2,
        )
        for call in recorder.calls:
            self.assert_no_tokens(" ".join(call["args"]))

    def test_collector_is_selected_by_alloy_controller_owner_uid(self):
        respond, _ = self.responder()
        with patch.object(BOOT, "run", Recorder(respond)):
            self.assertEqual(
                BOOT.collector_workloads(self.cluster(), ALLOY_UID),
                ["deployment.apps/" + BOOT.COLLECTOR_INSTANCE],
            )
            self.assertEqual(
                BOOT.collector_workloads(self.cluster(), "missing-uid"), []
            )

    def test_alloy_identity_is_checked(self):
        recorder = Recorder(
            lambda args, data: completed(
                args,
                json.dumps(
                    {"kind": "Alloy", "metadata": {"name": "other", "uid": ALLOY_UID}}
                ).encode(),
            )
        )
        with patch.object(BOOT, "run", recorder), self.assertRaises(CloudError):
            BOOT.collector_uid(self.cluster())
        self.assertEqual(
            recorder.calls[0]["args"][1:4],
            ["get", BOOT.COLLECTOR_RESOURCE, BOOT.COLLECTOR_INSTANCE],
        )

    def test_token_rotation_restarts_only_owner_selected_collector(self):
        recorder = self.install("previous-ingest-value")
        restarts = [
            call["args"][3]
            for call in recorder.calls
            if call["args"][1:3] == ["rollout", "restart"]
        ]
        self.assertEqual(restarts, ["deployment.apps/" + BOOT.COLLECTOR_INSTANCE])
        for name in [
            "unrelated-same-label",
            "stale-owner",
            "non-controller",
            "alloy-operator",
            "kube-state-metrics",
            "node-exporter",
        ]:
            self.assertFalse([item for item in restarts if name in item], name)
        statuses = [
            call["args"][3]
            for call in recorder.calls
            if call["args"][1:3] == ["rollout", "status"]
        ]
        self.assertIn("daemonset.apps/framoryx-observability-node-exporter", statuses)
        self.assertIn("deployment.apps/" + BOOT.COLLECTOR_INSTANCE, statuses)

    def test_unchanged_or_new_secret_does_not_restart(self):
        for existing in [TOKENS["GRAFANA_CLOUD_TOKEN"], None]:
            with self.subTest(existing=existing is not None):
                shutil.rmtree(self.temporary / "hml-1-crds", ignore_errors=True)
                (self.temporary / "hml-1-observability.yaml").unlink(missing_ok=True)
                recorder = self.install(existing)
                self.assertFalse(
                    [
                        call
                        for call in recorder.calls
                        if call["args"][1:3] == ["rollout", "restart"]
                    ]
                )

    def test_missing_alloy_is_awaited_until_created(self):
        respond, attempts = self.responder(alloy_after=2)
        sleeps = []
        with patch.object(BOOT, "run", Recorder(respond)):
            self.assertEqual(
                BOOT.await_collector(self.cluster(), timeout=300, sleep=sleeps.append),
                ["deployment.apps/" + BOOT.COLLECTOR_INSTANCE],
            )
        self.assertEqual(attempts["alloy"], 3)
        self.assertEqual(sleeps, [5, 5])

    def test_collector_wait_is_bounded(self):
        cluster = self.cluster()
        recorder = Recorder(lambda args, data: completed(args, b"", 1))
        with (
            patch.object(BOOT, "run", recorder),
            patch.object(BOOT.time, "monotonic", side_effect=[0, 0, 400]),
        ):
            with self.assertRaises(CloudError):
                BOOT.await_collector(cluster, timeout=300, sleep=lambda seconds: None)
        self.assertFalse(
            [
                call
                for call in recorder.calls
                if "deployment,statefulset,daemonset" in call["args"]
            ]
        )


class CanaryTest(Fixture):
    def test_payload_shape_preserves_prometheus_naming_and_low_cardinality(self):
        payloads = BOOT.canary_payloads(
            "framoryx-hml-hml-1", "run-1", "a" * 32, "b" * 16, 1_700_000_000_000_000_000
        )
        self.assertEqual(set(payloads), {"/v1/metrics", "/v1/logs", "/v1/traces"})
        resource = payloads["/v1/metrics"]["resourceMetrics"][0]["resource"][
            "attributes"
        ]
        self.assertEqual(
            {item["key"]: item["value"]["stringValue"] for item in resource},
            {
                "service.name": "framoryx-platform-validation",
                "k8s.cluster.name": "framoryx-hml-hml-1",
                "cluster": "framoryx-hml-hml-1",
            },
        )
        metric = payloads["/v1/metrics"]["resourceMetrics"][0]["scopeMetrics"][0][
            "metrics"
        ][0]
        self.assertEqual(metric["name"], "framoryx.app.platform.canary")
        self.assertNotIn("unit", metric)
        self.assertTrue(metric["sum"]["isMonotonic"])
        self.assertEqual(metric["sum"]["aggregationTemporality"], 2)
        point = metric["sum"]["dataPoints"][0]
        self.assertEqual(
            point["attributes"],
            [{"key": "cluster", "value": {"stringValue": "framoryx-hml-hml-1"}}],
        )
        self.assertGreater(int(point["asInt"]), 0)
        self.assertNotIn("run-1", json.dumps(payloads["/v1/metrics"]))
        self.assertIsInstance(point["timeUnixNano"], str)
        record = payloads["/v1/logs"]["resourceLogs"][0]["scopeLogs"][0]["logRecords"][
            0
        ]
        self.assertEqual(json.loads(record["body"]["stringValue"])["runId"], "run-1")
        self.assertEqual(json.loads(record["body"]["stringValue"])["traceId"], "a" * 32)
        self.assertEqual((record["traceId"], record["spanId"]), ("a" * 32, "b" * 16))
        span = payloads["/v1/traces"]["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
        self.assertEqual(
            span["attributes"], [{"key": "run.id", "value": {"stringValue": "run-1"}}]
        )
        self.assertLess(int(span["startTimeUnixNano"]), int(span["endTimeUnixNano"]))

    def test_payload_satisfies_existing_verifier(self):
        spec = importlib.util.spec_from_file_location(
            "grafana_cloud", ROOT / "scripts/grafana-cloud.py"
        )
        cloud = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cloud)
        payloads = BOOT.canary_payloads(
            "framoryx-hml-hml-1", "run-1", "a" * 32, "b" * 16, 1
        )
        self.assertTrue(cloud.trace_found(payloads["/v1/traces"], "run-1", "a" * 32))
        body = payloads["/v1/logs"]["resourceLogs"][0]["scopeLogs"][0]["logRecords"][0][
            "body"
        ]["stringValue"]
        self.assertTrue(
            cloud.log_found(
                {
                    "status": "success",
                    "data": {
                        "resultType": "streams",
                        "result": [{"values": [["1", body]]}],
                    },
                },
                "run-1",
                "a" * 32,
            )
        )

    def process(self, exit_code=None):
        class Process:
            def __init__(self, *args, **kwargs):
                self.args = args
                self.kwargs = kwargs
                self.terminated = False
                self.waited = False

            def poll(self):
                return 0 if self.terminated or exit_code is not None else None

            def terminate(self):
                self.terminated = True

            def wait(self, timeout):
                self.waited = True
                return 0

            def kill(self):
                self.terminated = True

        created = []

        def spawn(*args, **kwargs):
            created.append(Process(*args, **kwargs))
            return created[-1]

        return created, spawn

    class Socket:
        def close(self):
            pass

    def test_port_forward_is_local_and_stopped_on_success(self):
        created, spawn = self.process()
        with BOOT.port_forward(
            self.cluster(), spawn=spawn, connect=lambda address, timeout: self.Socket()
        ) as port:
            self.assertGreater(port, 0)
        args = created[0].args[0]
        self.assertEqual(args[:3], ["kubectl", "port-forward", "service/framoryx-otlp"])
        self.assertEqual(args[args.index("--address") + 1], "127.0.0.1")
        self.assertTrue(args[3].endswith(":4318"))
        self.assertTrue(created[0].terminated and created[0].waited)

    def test_port_forward_is_stopped_on_failure_and_interrupt(self):
        for error in [CloudError("falha"), KeyboardInterrupt()]:
            with self.subTest(error=type(error).__name__):
                created, spawn = self.process()
                with self.assertRaises(type(error)):
                    with BOOT.port_forward(
                        self.cluster(),
                        spawn=spawn,
                        connect=lambda address, timeout: self.Socket(),
                    ):
                        raise error
                self.assertTrue(created[0].terminated)

    def test_port_forward_reports_early_exit(self):
        created, spawn = self.process(exit_code=1)
        with self.assertRaises(CloudError):
            with BOOT.port_forward(
                self.cluster(),
                spawn=spawn,
                connect=lambda address, timeout: self.Socket(),
            ):
                pass

    def test_canary_runs_verifier_with_generated_identifiers(self):
        sent = []
        stopped = []

        @contextmanager
        def forward(cluster):
            try:
                yield 14318
            finally:
                stopped.append(cluster.key)

        recorder = Recorder()
        BOOT.run_canary(
            self.cluster(),
            self.deadline,
            forward=forward,
            sender=lambda port, payloads: sent.append((port, payloads)),
            runner=recorder,
        )
        args = recorder.calls[0]["args"]
        self.assertEqual(args[2:5], ["verify", "--cluster", "framoryx-hml-hml-1"])
        trace_id, run_id = (
            args[args.index("--trace-id") + 1],
            args[args.index("--run-id") + 1],
        )
        self.assertRegex(trace_id, r"^[0-9a-f]{32}$")
        self.assertRegex(run_id, r"^[0-9a-f-]{36}$")
        span = sent[0][1]["/v1/traces"]["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
        self.assertEqual(span["traceId"], trace_id)
        self.assertRegex(span["spanId"], r"^[0-9a-f]{16}$")
        self.assertEqual(stopped, ["hml-1"])
        self.assertLessEqual(recorder.calls[0]["timeout"], 360)

    def test_canary_failure_still_stops_forward(self):
        stopped = []

        @contextmanager
        def forward(cluster):
            try:
                yield 14318
            finally:
                stopped.append(True)

        def sender(port, payloads):
            raise CloudError("recusado")

        runner = Recorder()
        with self.assertRaises(CloudError):
            BOOT.run_canary(
                self.cluster(),
                self.deadline,
                forward=forward,
                sender=sender,
                runner=runner,
            )
        self.assertEqual(stopped, [True])
        self.assertEqual(runner.calls, [])


class DeadlineTest(unittest.TestCase):
    def test_waits_are_capped_by_global_budget(self):
        now = [0]
        deadline = BOOT.Deadline(100, clock=lambda: now[0])
        self.assertEqual(deadline.seconds(600), 95)
        self.assertEqual(deadline.seconds(30), 30)
        now[0] = 90
        with self.assertRaises(CloudError):
            deadline.seconds(30)


class OfflineRenderTest(unittest.TestCase):
    def chart(self, variable, digest, required_flags):
        chart = os.environ.get(variable, "")
        if not shutil.which("helm") or not chart or not Path(chart).is_file():
            if any(os.environ.get(flag) == "1" for flag in required_flags):
                self.fail(
                    "Helm e " + variable + " obrigatórios para a prova de renderização."
                )
            self.skipTest(
                "Defina " + variable + " para renderizar o chart oficial fixado."
            )
        self.assertEqual(hashlib.sha256(Path(chart).read_bytes()).hexdigest(), digest)
        return chart

    def render(self, release, chart, namespace, *values, extra=()):
        arguments = [
            "helm",
            "template",
            release,
            chart,
            "--namespace",
            namespace,
            "--kube-version",
            KUBE_VERSION,
            *extra,
        ]
        for value in values:
            arguments += ["--values", str(value)]
        result = subprocess.run(arguments, capture_output=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr.decode()[-2000:])
        return result.stdout.decode(), [
            item for item in yaml.safe_load_all(result.stdout) if item
        ]

    def test_observability_chart_renders_expected_collector(self):
        chart = self.chart(
            "FRAMORYX_TEST_MONITORING_CHART",
            json.loads(BOOT.OBSERVABILITY_CHARTS.read_text())["k8s-monitoring"][
                "sha256"
            ],
            ["FRAMORYX_REQUIRE_KUBERNETES_CHARTS", "FRAMORYX_REQUIRE_MONITORING_CHART"],
        )
        with tempfile.TemporaryDirectory() as temporary:
            values = Path(temporary) / "values.yaml"
            values.write_text(
                BOOT.observability_values(
                    BOOT.OBSERVABILITY_VALUES.read_text(),
                    "framoryx-hml-hml-1",
                    "https://otlp-gateway-prod-us-east-0.grafana.net/otlp",
                )
            )
            output, documents = self.render(
                BOOT.OBSERVABILITY_RELEASE,
                chart,
                BOOT.OBSERVABILITY_NAMESPACE,
                values,
                extra=["--skip-crds"],
            )
        alloys = [item for item in documents if item["kind"] == "Alloy"]
        self.assertEqual(
            [item["metadata"]["name"] for item in alloys], [BOOT.COLLECTOR_INSTANCE]
        )
        self.assertEqual(alloys[0]["apiVersion"], "collectors.grafana.com/v1alpha1")
        self.assertEqual(
            alloys[0]["metadata"]["namespace"], BOOT.OBSERVABILITY_NAMESPACE
        )
        service = next(
            item
            for item in documents
            if item["kind"] == "Service"
            and item["metadata"]["name"] == BOOT.OTLP_SERVICE
        )
        self.assertEqual(service["spec"].get("type", "ClusterIP"), "ClusterIP")
        self.assertIn(4318, [port["port"] for port in service["spec"]["ports"]])
        self.assertFalse(
            [item for item in documents if item["kind"] == "CustomResourceDefinition"]
        )
        self.assertNotIn("Ingress", {item["kind"] for item in documents})
        for value in TOKENS.values():
            self.assertNotIn(value, output)

    def test_argocd_chart_renders_private_local_cluster(self):
        chart = self.chart(
            "FRAMORYX_ARGOCD_CHART",
            json.loads(BOOT.CHARTS.read_text())["artifacts"]["argo-cd"]["sha256"],
            ["FRAMORYX_REQUIRE_KUBERNETES_CHARTS"],
        )
        with tempfile.TemporaryDirectory() as temporary:
            generated = Path(temporary) / "generated.json"
            generated.write_text(
                json.dumps(
                    BOOT.argocd_values(
                        BOOT.validate_inventory(inventory())["clusters"][0]
                    )
                )
            )
            _, documents = self.render(
                "argocd", chart, BOOT.ARGOCD_NAMESPACE, BOOT.ARGOCD_VALUES, generated
            )
        services = [item for item in documents if item["kind"] == "Service"]
        self.assertTrue(services)
        self.assertTrue(
            all(
                item["spec"].get("type", "ClusterIP") == "ClusterIP"
                for item in services
            )
        )
        self.assertNotIn("Ingress", {item["kind"] for item in documents})
        clusters = [
            item
            for item in documents
            if item["kind"] == "Secret"
            and item["metadata"].get("labels", {}).get("argocd.argoproj.io/secret-type")
            == "cluster"
        ]
        self.assertEqual(len(clusters), 1)
        data = clusters[0]["stringData"]
        self.assertEqual(
            (data["name"], data["server"]), ("hml-1", "https://kubernetes.default.svc")
        )
        self.assertNotIn("bearerToken", data["config"])
        for item in documents:
            if item["kind"] in ("Deployment", "StatefulSet"):
                for container in item["spec"]["template"]["spec"]["containers"]:
                    context = container.get("securityContext", {})
                    self.assertTrue(
                        context.get("runAsNonRoot")
                        or item["spec"]["template"]["spec"]
                        .get("securityContext", {})
                        .get("runAsNonRoot"),
                        item["metadata"]["name"],
                    )
                    self.assertTrue(
                        context.get("readOnlyRootFilesystem"), item["metadata"]["name"]
                    )
                    self.assertEqual(
                        context.get("capabilities", {}).get("drop"),
                        ["ALL"],
                        item["metadata"]["name"],
                    )


if __name__ == "__main__":
    unittest.main()
