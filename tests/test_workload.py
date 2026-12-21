import copy
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]
CHART = ROOT / "charts/workload"
HELM = os.environ.get("HELM", "helm")


def render(values, namespace="example-hml"):
    with tempfile.TemporaryDirectory() as directory:
        config = Path(directory) / "config.yaml"
        config.write_text(json.dumps(values))
        return subprocess.run(
            [HELM, "template", "sample", str(CHART), "--namespace", namespace, "-f", str(config)],
            capture_output=True, text=True, check=False,
        )


def resources(values):
    result = render(values)
    if result.returncode:
        raise AssertionError(result.stderr)
    return {item["kind"]: item for item in yaml.safe_load_all(result.stdout) if item}


class WorkloadTests(unittest.TestCase):
    def setUp(self):
        self.api = yaml.safe_load((ROOT / "examples/api/config.yaml").read_text())
        self.worker = yaml.safe_load((ROOT / "examples/worker/config.yaml").read_text())

    def test_disabled_defaults_do_not_create_resources(self):
        values = yaml.safe_load((CHART / "values.yaml").read_text())
        result = render(values, "default")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse([x for x in yaml.safe_load_all(result.stdout) if x])

    def test_api_renders_internal_service_route_and_hpa(self):
        objects = resources(self.api)
        self.assertEqual(set(objects), {"Deployment", "Service", "ConfigMap", "ServiceAccount", "HTTPRoute", "HorizontalPodAutoscaler"})
        self.assertEqual(objects["Service"]["spec"]["type"], "ClusterIP")
        deployment = objects["Deployment"]
        self.assertNotIn("replicas", deployment["spec"])
        labels = deployment["spec"]["selector"]["matchLabels"]
        self.assertEqual(labels, deployment["spec"]["template"]["metadata"]["labels"])
        self.assertEqual(labels, objects["Service"]["spec"]["selector"])
        route = objects["HTTPRoute"]["spec"]
        self.assertEqual(route["rules"][0]["backendRefs"][0]["name"], "sample")
        self.assertEqual(objects["HorizontalPodAutoscaler"]["spec"]["scaleTargetRef"]["name"], "sample")
        pod = deployment["spec"]["template"]["spec"]
        self.assertFalse(pod["automountServiceAccountToken"])
        self.assertTrue(pod["securityContext"]["runAsNonRoot"])
        self.assertIn("fsGroup", pod["securityContext"])
        container = pod["containers"][0]
        self.assertIn("@sha256:", container["image"])
        self.assertTrue(container["securityContext"]["readOnlyRootFilesystem"])

    def test_worker_does_not_require_http_or_autoscaling(self):
        objects = resources(self.worker)
        self.assertNotIn("Service", objects)
        self.assertNotIn("HTTPRoute", objects)
        self.assertNotIn("HorizontalPodAutoscaler", objects)
        pod = objects["Deployment"]["spec"]["template"]["spec"]
        self.assertNotIn("ports", pod["containers"][0])
        self.assertEqual(objects["Deployment"]["spec"]["replicas"], 1)
        self.assertIn("emptyDir", pod["volumes"][0])

    def test_config_changes_trigger_rollout_without_changing_selectors(self):
        first = resources(self.api)["Deployment"]["spec"]
        self.api["configMap"]["data"]["APPLICATION_MODE"] = "updated"
        second = resources(self.api)["Deployment"]["spec"]
        self.assertNotEqual(first["template"]["metadata"]["annotations"]["checksum/config"], second["template"]["metadata"]["annotations"]["checksum/config"])
        self.assertEqual(first["selector"], second["selector"])

    def test_secret_material_is_referenced_only(self):
        self.worker["secretRefs"] = [{"name": "runtime"}]
        self.worker["secretMounts"] = [{"name": "identity", "secretName": "identity-pem", "mountPath": "/identity"}]
        objects = resources(self.worker)
        self.assertNotIn("Secret", objects)
        pod = objects["Deployment"]["spec"]["template"]["spec"]
        self.assertIn({"secretRef": {"name": "runtime"}}, pod["containers"][0]["envFrom"])
        self.assertIn({"name": "identity", "secret": {"secretName": "identity-pem"}}, pod["volumes"])
        self.assertIn({"name": "identity", "mountPath": "/identity", "readOnly": True}, pod["containers"][0]["volumeMounts"])

    def test_schema_and_cross_field_constraints_reject_invalid_values(self):
        changes = [
            {"unknownField": True},
            {"application": {"name": "INVALID"}},
            {"application": {"name": "a" * 54}},
            {"image": {"repository": "example.invalid/api", "digest": "latest"}},
            {"configMap": {"enabled": True, "data": {"NUMBER": 42}}},
            {"service": {"enabled": False}},
            {"hpa": {"enabled": True, "minReplicas": 4, "maxReplicas": 2}},
            {"route": {"enabled": True, "host": ""}},
            {"replicaCount": 0},
            {"terminationGracePeriodSeconds": 0},
            {"template": {"version": "9.0.0"}},
            {"probes": {"readiness": {"httpGet": {"path": "/", "port": 8080}, "exec": {"command": ["true"]}}}},
            {"secretMounts": [{"name": "scratch", "secretName": "runtime", "mountPath": "/identity"}]},
        ]
        for change in changes:
            with self.subTest(change=change):
                values = copy.deepcopy(self.api)
                for key, value in change.items():
                    values[key] = value
                self.assertNotEqual(render(values).returncode, 0)

    def test_worker_scheduling_and_ephemeral_resources(self):
        deployment = resources(self.worker)["Deployment"]
        pod = deployment["spec"]["template"]["spec"]
        self.assertEqual(pod["nodeSelector"], {"framoryx.io/workload": "extraction"})
        self.assertEqual(pod["tolerations"], [{
            "key": "framoryx.io/workload", "operator": "Equal",
            "value": "extraction", "effect": "NoSchedule",
        }])
        self.assertEqual(pod["containers"][0]["resources"]["requests"]["ephemeral-storage"], "1Gi")
        self.assertEqual(pod["containers"][0]["resources"]["limits"]["ephemeral-storage"], "2Gi")
        self.assertEqual(pod["volumes"][0]["emptyDir"]["sizeLimit"], "1Gi")
        self.assertEqual(deployment["spec"]["selector"]["matchLabels"], deployment["spec"]["template"]["metadata"]["labels"])

    def test_optional_scheduling_preserves_api_and_local_defaults(self):
        for sample in [self.api, self.worker]:
            values = copy.deepcopy(sample)
            values.pop("nodeSelector", None)
            values.pop("tolerations", None)
            for resource_type in ["requests", "limits"]:
                values.get("resources", {}).get(resource_type, {}).pop("ephemeral-storage", None)
            pod = resources(values)["Deployment"]["spec"]["template"]["spec"]
            self.assertNotIn("nodeSelector", pod)
            self.assertNotIn("tolerations", pod)
            self.assertNotIn("ephemeral-storage", pod["containers"][0]["resources"]["requests"])
            self.assertNotIn("ephemeral-storage", pod["containers"][0]["resources"]["limits"])
            values.update({"nodeSelector": {}, "tolerations": []})
            explicit = resources(values)["Deployment"]["spec"]["template"]["spec"]
            self.assertEqual(pod, explicit)
            self.assertFalse(pod["automountServiceAccountToken"])
            self.assertTrue(pod["containers"][0]["securityContext"]["readOnlyRootFilesystem"])

    def test_label_names_and_values_follow_kubernetes_shape(self):
        valid = [
            {"key": ""}, {"example.com/key": "a_1.Z-2"},
            {"Uppercase_Name": "Value"}, {"a" * 63: "v" * 63},
            {".".join(["a" * 63] * 3 + ["a" * 61]) + "/key": "x"},
        ]
        for selector in valid:
            with self.subTest(selector=selector):
                values = copy.deepcopy(self.api)
                values["nodeSelector"] = selector
                self.assertEqual(resources(values)["Deployment"]["spec"]["template"]["spec"]["nodeSelector"], selector)

        invalid = [
            {"": "x"}, {"bad key": "x"}, {"UPPER.example/key": "x"},
            {"a" * 64: "x"}, {"example.com/": "x"}, {"a/b/c": "x"},
            {"example.com/key": "v" * 64}, {"key": "bad value"}, {"key": 1},
            {"key": True}, ["key=value"],
            {".".join(["a" * 63] * 4) + "/key": "x"},
        ]
        for selector in invalid:
            with self.subTest(selector=selector):
                values = copy.deepcopy(self.api)
                values["nodeSelector"] = selector
                self.assertNotEqual(render(values).returncode, 0)

    def test_tolerations_support_exists_and_noexecute(self):
        valid = [
            {"operator": "Exists"},
            {"key": "", "operator": "Exists", "effect": ""},
            {"key": "example.com/key", "value": "value", "effect": "NoSchedule"},
            {"key": "example.com/key", "operator": "Exists", "effect": "NoExecute", "tolerationSeconds": 0},
            {"key": "example.com/key", "operator": "Equal", "value": "value", "effect": "NoExecute", "tolerationSeconds": 30},
        ]
        for toleration in valid:
            with self.subTest(toleration=toleration):
                values = copy.deepcopy(self.api)
                values["tolerations"] = [toleration]
                pod = resources(values)["Deployment"]["spec"]["template"]["spec"]
                self.assertEqual(pod["tolerations"], [toleration])

    def test_invalid_tolerations_are_rejected(self):
        invalid = [
            {}, {"key": ""}, {"operator": "Unknown"}, {"operator": "Exists", "value": "x"},
            {"key": "bad key"}, {"key": "x", "effect": "NO_SCHEDULE"},
            {"key": "x", "effect": "NoSchedule", "tolerationSeconds": 1},
            {"operator": "Exists", "tolerationSeconds": 1},
            {"operator": "Exists", "effect": "NoExecute", "tolerationSeconds": -1},
            {"operator": "Exists", "effect": "NoExecute", "tolerationSeconds": 1.5},
            {"operator": "Exists", "effect": "NoExecute", "tolerationSeconds": "1"},
            {"key": "x", "unexpected": True},
        ]
        for toleration in invalid:
            with self.subTest(toleration=toleration):
                values = copy.deepcopy(self.api)
                values["tolerations"] = [toleration]
                self.assertNotEqual(render(values).returncode, 0)

    def test_ephemeral_storage_quantities_preserve_units(self):
        for quantity in ["1", "1Gi", "500Mi", "1.5Gi", "1e9"]:
            with self.subTest(quantity=quantity):
                values = copy.deepcopy(self.worker)
                values["resources"]["requests"]["ephemeral-storage"] = quantity
                values["resources"]["limits"]["ephemeral-storage"] = quantity
                container = resources(values)["Deployment"]["spec"]["template"]["spec"]["containers"][0]
                self.assertEqual(container["resources"]["requests"]["ephemeral-storage"], quantity)
                self.assertEqual(container["resources"]["limits"]["ephemeral-storage"], quantity)
        for quantity in ["0", "0Gi", "-1Gi", "1GB", 1, True, ""]:
            with self.subTest(quantity=quantity):
                values = copy.deepcopy(self.worker)
                values["resources"]["requests"]["ephemeral-storage"] = quantity
                self.assertNotEqual(render(values).returncode, 0)

    def test_namespace_mismatch_fails(self):
        self.assertNotEqual(render(self.api, "another-namespace").returncode, 0)


class GitOpsTests(unittest.TestCase):
    def test_discovery_uses_explicit_opt_in_and_same_commit_for_values(self):
        appset = yaml.safe_load((ROOT / "gitops/hml/applicationset.yaml").read_text())["spec"]
        generators = appset["generators"][0]["matrix"]["generators"]
        provider = generators[0]["scmProvider"]
        self.assertEqual(provider["github"]["organization"], "Framoryx")
        self.assertFalse(provider["github"]["allBranches"])
        self.assertEqual(provider["filters"][0]["pathsExist"], ["deploy/config.yaml"])
        self.assertIn("framoryx-deploy", provider["filters"][0]["labelMatch"])
        self.assertEqual(generators[1]["git"]["revision"], "{{ .sha }}")
        application = appset["template"]["spec"]
        self.assertEqual(application["sources"][1]["targetRevision"], "{{ .sha }}")
        self.assertEqual(application["sources"][0]["helm"]["valueFiles"], ["$values/deploy/config.yaml"])
        self.assertNotIn("automated", application["syncPolicy"])
        self.assertEqual(application["project"], "framoryx-hml")
        self.assertTrue(appset["syncPolicy"]["preserveResourcesOnDeletion"])

    def test_project_limits_destinations_and_resource_kinds(self):
        project = yaml.safe_load((ROOT / "gitops/hml/project.yaml").read_text())["spec"]
        self.assertEqual(project["destinations"], [{"name": "hml-1", "namespace": "framoryx-hml"}])
        self.assertEqual(project["clusterResourceBlacklist"], [{"group": "*", "kind": "*"}])
        kinds = {entry["kind"] for entry in project["namespaceResourceWhitelist"]}
        self.assertEqual(kinds, {"Deployment", "Service", "ConfigMap", "ServiceAccount", "HorizontalPodAutoscaler", "HTTPRoute"})
        self.assertEqual(project["sourceRepos"], ["https://github.com/Framoryx/*"])


if __name__ == "__main__":
    unittest.main()
