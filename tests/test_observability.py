import argparse
import base64
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch
import urllib.error
import urllib.parse

import yaml

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "grafana_cloud", ROOT / "scripts/grafana-cloud.py"
)
CLOUD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CLOUD)
TOKEN = "private-test-value-not-a-real-token"
CLUSTER = "framoryx-hml-1"
TRACE = "1" * 32
RUN = "validation-123"
SOURCES = [
    {"type": source_type, "uid": name + "-uid", "name": "grafanacloud-" + name}
    for name, source_type in CLOUD.DATASOURCES.items()
]
METRIC = {
    "status": "success",
    "data": {"resultType": "vector", "result": [{"value": [1, "1"]}]},
}
LOG = {
    "status": "success",
    "data": {
        "resultType": "streams",
        "result": [{"values": [["1", json.dumps({"runId": RUN, "traceId": TRACE})]]}],
    },
}
TRACE_BODY = {
    "batches": [
        {
            "scopeSpans": [
                {
                    "spans": [
                        {
                            "traceId": TRACE,
                            "attributes": [
                                {"key": "run.id", "value": {"stringValue": RUN}}
                            ],
                        }
                    ]
                }
            ]
        }
    ]
}


class Response:
    def __init__(self, payload, status=200):
        self.payload = payload
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, size):
        return self.payload[:size]


class CloudHTTPTests(unittest.TestCase):
    def test_stack_origin_rejects_credentials_redirect_targets_and_arbitrary_paths(
        self,
    ):
        invalid = [
            "http://test.grafana.net",
            "https://evil.example",
            "https://test.grafana.net.evil.example",
            "https://user:password@test.grafana.net",
            "https://test.grafana.net/api",
            "https://test.grafana.net?token=private",
            "https://test.grafana.net#fragment",
            "https://test.grafana.net:444",
            "https://test.grafana.net\n",
            "https://test.grafana.net\\@evil.example",
            "https://test.grafana.net..",
            "",
        ]
        for url in invalid:
            with self.subTest(url=url), self.assertRaises(CLOUD.ValidationError):
                CLOUD.stack_url(url)
        self.assertEqual(
            CLOUD.stack_url("https://test.grafana.net/"), "https://test.grafana.net"
        )

    def test_bearer_auth_only_reaches_validated_origin_with_bounded_timeout(self):
        opener = Mock()
        opener.open.return_value = Response(b'{"status":"success"}')
        client = CLOUD.Client("https://test.grafana.net", TOKEN, opener=opener)
        self.assertEqual(
            client.request("GET", "/api/datasources"), {"status": "success"}
        )
        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, "https://test.grafana.net/api/datasources")
        self.assertEqual(request.get_header("Authorization"), "Bearer " + TOKEN)
        self.assertEqual(opener.open.call_args.kwargs["timeout"], 10)
        self.assertIsNone(
            CLOUD.NoRedirect().redirect_request(
                None, None, 302, "", {}, "https://evil.example"
            )
        )

    def test_http_errors_do_not_disclose_credentials_or_remote_body(self):
        for status in [302, 401, 403, 429, 500]:
            opener = Mock()
            opener.open.side_effect = urllib.error.HTTPError(
                "https://test.grafana.net",
                status,
                TOKEN,
                {},
                io.BytesIO(TOKEN.encode()),
            )
            client = CLOUD.Client("https://test.grafana.net", TOKEN, opener=opener)
            with (
                self.subTest(status=status),
                self.assertRaises(CLOUD.APIError) as raised,
            ):
                client.request("GET", "/api/datasources")
            self.assertNotIn(TOKEN, str(raised.exception))
            self.assertEqual(raised.exception.retryable, status in [429, 500])
            self.assertEqual(opener.open.call_count, 1)

    def test_transport_error_does_not_disclose_provider_message(self):
        opener = Mock()
        opener.open.side_effect = urllib.error.URLError(TOKEN)
        client = CLOUD.Client("https://test.grafana.net", TOKEN, opener=opener)
        with self.assertRaises(CLOUD.APIError) as raised:
            client.request("GET", "/api/datasources")
        self.assertNotIn(TOKEN, str(raised.exception))
        self.assertTrue(raised.exception.retryable)

    def test_invalid_json_and_response_limit_are_failures(self):
        for payload in [b"not-json", b"{" + b" " * CLOUD.MAX_RESPONSE_BYTES]:
            opener = Mock()
            opener.open.return_value = Response(payload)
            client = CLOUD.Client("https://test.grafana.net", TOKEN, opener=opener)
            with self.subTest(length=len(payload)), self.assertRaises(CLOUD.APIError):
                client.request("GET", "/api/datasources")

    def test_expired_deadline_does_not_start_network_request(self):
        opener = Mock()
        client = CLOUD.Client(
            "https://test.grafana.net", TOKEN, opener=opener, deadline=1
        )
        with (
            patch.object(CLOUD.time, "monotonic", return_value=2),
            self.assertRaises(CLOUD.APIError),
        ):
            client.request("GET", "/api/datasources")
        opener.open.assert_not_called()

    def test_missing_token_does_not_start_network_and_output_is_sanitized(self):
        stderr, stdout = io.StringIO(), io.StringIO()
        with (
            patch.dict(
                os.environ,
                {"GRAFANA_CLOUD_STACK_URL": "https://test.grafana.net"},
                clear=True,
            ),
            patch.object(CLOUD.urllib.request, "build_opener") as opener,
            redirect_stderr(stderr),
            redirect_stdout(stdout),
        ):
            self.assertEqual(CLOUD.main(["publish"]), 1)
        opener.assert_not_called()
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn("API_TOKEN", stderr.getvalue())


class CloudEvidenceTests(unittest.TestCase):
    def client(self, results):
        return argparse.Namespace(deadline=None, request=Mock(side_effect=results))

    def test_publish_preserves_stable_uid_overwrites_and_selects_datasources(self):
        client = self.client([SOURCES, {"status": "success", "uid": "framoryx-hml"}])
        with patch.dict(os.environ, {}, clear=True):
            CLOUD.publish(client)
        method, path, body = client.request.call_args.args
        self.assertEqual((method, path), ("POST", "/api/dashboards/db"))
        self.assertTrue(body["overwrite"])
        self.assertIsNone(body["dashboard"]["id"])
        self.assertEqual(body["dashboard"]["uid"], "framoryx-hml")
        variables = {
            item["name"]: item for item in body["dashboard"]["templating"]["list"]
        }
        self.assertEqual(variables["metrics"]["current"]["value"], "metrics-uid")
        self.assertNotIn(TOKEN, json.dumps(body))

    def test_ambiguous_datasource_requires_explicit_choice(self):
        client = self.client(
            [
                SOURCES
                + [
                    {
                        "type": "prometheus",
                        "uid": "second",
                        "name": "grafanacloud-second",
                    }
                ]
            ]
        )
        with (
            patch.dict(os.environ, {}, clear=True),
            self.assertRaises(CLOUD.ValidationError),
        ):
            CLOUD.source_selection(client)
        client = self.client(
            [
                SOURCES
                + [
                    {
                        "type": "prometheus",
                        "uid": "second",
                        "name": "grafanacloud-second",
                    }
                ]
            ]
        )
        with patch.dict(
            os.environ, {"GRAFANA_CLOUD_METRICS_DATASOURCE_UID": "second"}, clear=True
        ):
            self.assertEqual(CLOUD.source_selection(client)["metrics"]["uid"], "second")

    def test_each_signal_requires_positive_and_matching_evidence(self):
        self.assertTrue(CLOUD.metric_found(METRIC))
        self.assertFalse(
            CLOUD.metric_found(
                {
                    "status": "success",
                    "data": {"resultType": "vector", "result": [{"value": [1, "NaN"]}]},
                }
            )
        )
        self.assertFalse(
            CLOUD.metric_found(
                {"status": "success", "data": {"resultType": "vector", "result": []}}
            )
        )
        self.assertTrue(CLOUD.log_found(LOG, RUN, TRACE))
        self.assertFalse(CLOUD.log_found(LOG, "other-run", TRACE))
        self.assertFalse(CLOUD.log_found(LOG, RUN, "2" * 32))
        self.assertTrue(CLOUD.trace_found(TRACE_BODY, RUN))
        self.assertFalse(CLOUD.trace_found(TRACE_BODY, "other-run"))
        self.assertFalse(CLOUD.trace_found({}, RUN))

    def test_trace_requires_span_and_matching_trace_identity(self):
        self.assertFalse(
            CLOUD.trace_found(
                {"key": "run.id", "value": {"stringValue": RUN}}, RUN, TRACE
            )
        )
        self.assertTrue(CLOUD.trace_found(TRACE_BODY, RUN, TRACE))
        self.assertFalse(CLOUD.trace_found(TRACE_BODY, RUN, "2" * 32))
        encoded = json.loads(json.dumps(TRACE_BODY))
        encoded["batches"][0]["scopeSpans"][0]["spans"][0]["traceId"] = (
            base64.b64encode(bytes.fromhex(TRACE)).decode()
        )
        self.assertTrue(CLOUD.trace_found(encoded, RUN, TRACE))

    def test_verify_queries_all_three_sources_without_mutating_them(self):
        client = self.client([SOURCES, METRIC, LOG, TRACE_BODY])
        with patch.dict(os.environ, {}, clear=True):
            CLOUD.verify(client, CLUSTER, TRACE, RUN)
        paths = [call.args[1] for call in client.request.call_args_list]
        self.assertTrue(any("api/v1/query?" in path for path in paths))
        self.assertTrue(any("loki/api/v1/query_range?" in path for path in paths))
        self.assertTrue(any(path.endswith("/api/traces/" + TRACE) for path in paths))
        self.assertTrue(
            all(call.args[0] == "GET" for call in client.request.call_args_list)
        )
        metric_path = next(path for path in paths if "api/v1/query?" in path)
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(metric_path).query)[
            "query"
        ][0]
        self.assertIn('cluster="' + CLUSTER + '"', query)
        self.assertNotIn(RUN, query)

    def test_verify_retries_unavailable_trace_without_requerying_confirmed_signals(
        self,
    ):
        client = self.client(
            [
                SOURCES,
                METRIC,
                LOG,
                CLOUD.APIError("HTTP 404", retryable=True),
                TRACE_BODY,
            ]
        )
        with patch.dict(os.environ, {}, clear=True), patch.object(CLOUD.time, "sleep"):
            CLOUD.verify(client, CLUSTER, TRACE, RUN)
        self.assertEqual(client.request.call_count, 5)
        self.assertEqual(
            client.request.call_args_list[-1].args,
            client.request.call_args_list[-2].args,
        )

    def test_verify_timeout_reports_missing_signals_without_raw_payloads(self):
        client = self.client([SOURCES, {}, {}, {}])
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(CLOUD.time, "monotonic", side_effect=[0, 0, 2, 2]),
            self.assertRaises(CLOUD.ValidationError) as raised,
        ):
            CLOUD.verify(client, CLUSTER, TRACE, RUN, timeout=1)
        self.assertIn("metrics, logs, traces", str(raised.exception))
        self.assertNotIn(TOKEN, str(raised.exception))

    def test_bad_identifiers_are_rejected_before_queries(self):
        for cluster, trace, run in [
            ('bad"cluster', TRACE, RUN),
            (CLUSTER, "0" * 32, RUN),
            (CLUSTER, TRACE, 'run"injection'),
        ]:
            client = self.client([])
            with (
                self.subTest(cluster=cluster, trace=trace, run=run),
                self.assertRaises(CLOUD.ValidationError),
            ):
                CLOUD.verify(client, cluster, trace, run)
            client.request.assert_not_called()


class MonitoringValuesTests(unittest.TestCase):
    def setUp(self):
        self.values = yaml.safe_load((ROOT / "observability/values.yaml").read_text())

    def test_collectors_use_only_http_secret_references_and_bounded_storage(self):
        value = self.values["collectors"]["collector"]
        ports = value["alloy"]["extraPorts"]
        self.assertEqual([port["port"] for port in ports], [4318])
        self.assertFalse(
            self.values["applicationObservability"]["receivers"]["otlp"]["grpc"][
                "enabled"
            ]
        )
        self.assertEqual(value["extraService"]["fullname"], "framoryx-otlp")
        self.assertEqual(value["service"]["type"], "ClusterIP")
        self.assertFalse(value["alloy"]["mounts"]["varlog"])
        self.assertTrue(value["alloy"]["securityContext"]["runAsNonRoot"])
        self.assertTrue(value["alloy"]["securityContext"]["readOnlyRootFilesystem"])
        self.assertTrue(
            value["controller"]["volumes"]["extra"][0]["emptyDir"]["sizeLimit"]
        )
        for environment in value["alloy"]["extraEnv"]:
            self.assertNotIn("value", environment)
            self.assertEqual(
                environment["valueFrom"]["secretKeyRef"]["name"], "grafana-cloud"
            )
        serialized = json.dumps(self.values)
        self.assertNotIn(TOKEN, serialized)
        self.assertNotIn("hostPath", serialized)
        self.assertNotIn("password:", serialized)

    def test_all_required_signals_and_exporter_resources_are_explicit(self):
        for feature in [
            "clusterMetrics",
            "hostMetrics",
            "clusterEvents",
            "podLogsViaKubernetesApi",
            "applicationObservability",
        ]:
            self.assertTrue(self.values[feature]["enabled"])
            self.assertEqual(self.values[feature]["collector"], "collector")
        for exporter in ["node-exporter", "kube-state-metrics"]:
            config = self.values["telemetryServices"][exporter]
            self.assertTrue(config["deploy"])
            self.assertTrue(config["resources"]["requests"])
            self.assertTrue(config["resources"]["limits"])
        self.assertTrue(self.values["alloy-operator"]["resources"]["limits"])

    def test_dashboard_uses_dynamic_datasources_and_json_logs(self):
        dashboard = json.loads(CLOUD.DASHBOARD.read_text())
        self.assertEqual(dashboard["uid"], "framoryx-hml")
        sources = {panel["datasource"]["uid"] for panel in dashboard["panels"]}
        self.assertEqual(sources, {"${metrics}", "${logs}", "${traces}"})
        logs = next(panel for panel in dashboard["panels"] if panel["type"] == "logs")
        self.assertIn("| json", logs["targets"][0]["expr"])
        self.assertTrue(
            any(
                "framoryx_app_" in target.get("expr", "")
                for panel in dashboard["panels"]
                for target in panel["targets"]
            )
        )

    def test_official_pinned_chart_renders_the_security_and_telemetry_contract(self):
        path = os.environ.get("FRAMORYX_TEST_MONITORING_CHART")
        if not path or not shutil.which("helm"):
            if os.environ.get("FRAMORYX_REQUIRE_MONITORING_CHART") == "1":
                self.fail(
                    "Helm e FRAMORYX_TEST_MONITORING_CHART obrigatórios para a prova de renderização."
                )
            self.skipTest(
                "Defina FRAMORYX_TEST_MONITORING_CHART para validar o chart oficial fixado."
            )
        manifest = json.loads((ROOT / "observability/charts.json").read_text())[
            "k8s-monitoring"
        ]
        self.assertEqual(
            hashlib.sha256(Path(path).read_bytes()).hexdigest(), manifest["sha256"]
        )
        with tempfile.TemporaryDirectory(
            prefix="framoryx-observability-test-"
        ) as directory:
            values = Path(directory) / "values.yaml"
            values.write_text(
                (ROOT / "observability/values.yaml")
                .read_text()
                .replace("${CLUSTER_NAME}", CLUSTER)
                .replace(
                    "${GRAFANA_CLOUD_OTLP_URL}",
                    "https://otlp-gateway-prod-us-east-0.grafana.net/otlp",
                )
            )
            result = subprocess.run(
                [
                    "helm",
                    "template",
                    "framoryx-observability",
                    path,
                    "--namespace",
                    "observability",
                    "--kube-version",
                    "1.35.0",
                    "-f",
                    str(values),
                ],
                capture_output=True,
                text=True,
                timeout=60,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        objects = list(yaml.safe_load_all(result.stdout))
        self.assertFalse(any(item and item["kind"] == "Secret" for item in objects))
        service = next(
            item
            for item in objects
            if item
            and item["kind"] == "Service"
            and item["metadata"]["name"] == "framoryx-otlp"
        )
        self.assertEqual(service["spec"]["type"], "ClusterIP")
        self.assertEqual(
            [
                port["port"]
                for port in service["spec"]["ports"]
                if port["name"].startswith("otlp")
            ],
            [4318],
        )
        alloy = next(item for item in objects if item and item["kind"] == "Alloy")
        self.assertTrue(alloy["spec"]["alloy"]["securityContext"]["runAsNonRoot"])
        self.assertFalse(
            any(
                "hostPath" in volume
                for volume in alloy["spec"]["controller"]["volumes"]["extra"]
            )
        )
        config = "\n".join(
            str(value)
            for item in objects
            if item and item["kind"] == "ConfigMap"
            for value in item.get("data", {}).values()
        )
        self.assertIn("otelcol.exporter.otlphttp", config)
        self.assertIn('password = sys.env("GRAFANA_CLOUD_TOKEN")', config)
        self.assertNotIn('endpoint = "0.0.0.0:4317"', config)
        self.assertIn('endpoint = "0.0.0.0:4318"', config)


if __name__ == "__main__":
    unittest.main()
