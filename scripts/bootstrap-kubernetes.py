#!/usr/bin/env python3
import argparse
import base64
import binascii
import contextlib
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import secrets
import signal
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))

from platform_runtime import (
    CloudError,
    account_check,
    cloud_url,
    event,
    private_json,
    required,
    run,
)

REPOSITORY = Path(__file__).resolve().parents[1]
CHARTS = REPOSITORY / "kubernetes/charts.json"
ARGOCD_VALUES = REPOSITORY / "kubernetes/argocd/values.yaml"
OBSERVABILITY_CHARTS = REPOSITORY / "observability/charts.json"
OBSERVABILITY_VALUES = REPOSITORY / "observability/values.yaml"
GRAFANA_SCRIPT = REPOSITORY / "scripts/grafana-cloud.py"
FIELD_MANAGER = "framoryx-bootstrap"
ARGOCD_NAMESPACE = "argocd"
OBSERVABILITY_NAMESPACE = "observability"
OBSERVABILITY_RELEASE = "framoryx-observability"
COLLECTOR_INSTANCE = OBSERVABILITY_RELEASE + "-collector"
COLLECTOR_RESOURCE = "alloys.collectors.grafana.com"
WORKLOAD_RESOURCES = {
    "Deployment": "deployment.apps",
    "StatefulSet": "statefulset.apps",
    "DaemonSet": "daemonset.apps",
}
OTLP_SERVICE = "framoryx-otlp"
OTLP_PORT = 4318
PROJECT = "framoryx-hml"
IN_CLUSTER_SERVER = "https://kubernetes.default.svc"
RESERVED_NAMESPACES = {
    "default",
    "kube-system",
    "kube-public",
    "kube-node-lease",
    ARGOCD_NAMESPACE,
    OBSERVABILITY_NAMESPACE,
}
SECRET_VARIABLES = [
    "GRAFANA_CLOUD_TOKEN",
    "GRAFANA_CLOUD_API_TOKEN",
    "GITHUB_DISCOVERY_TOKEN",
]
DOWNLOAD_HOSTS = {
    "get.helm.sh",
    "dl.k8s.io",
    "cdn.dl.k8s.io",
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
}
MAX_DOWNLOAD_BYTES = 256 * 1024 * 1024
TOTAL_BUDGET_SECONDS = 1620
BASE_KINDS = [
    ("apps", "Deployment"),
    ("", "Service"),
    ("", "ConfigMap"),
    ("", "ServiceAccount"),
    ("autoscaling", "HorizontalPodAutoscaler"),
]
OPTIONAL_KINDS = {
    "httproutes.gateway.networking.k8s.io": ("gateway.networking.k8s.io", "HTTPRoute")
}
CANARY_SERVICE = "framoryx-platform-validation"
CANARY_METRIC = "framoryx.app.platform.canary"
NAME_PATTERN = r"[a-z][a-z0-9-]{0,19}"
NAMESPACE_PATTERN = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
ACCOUNT_PATTERN = r"[0-9]{12}"
REGION_PATTERN = r"[a-z]{2}(?:-[a-z]+)+-[0-9]+"
PREFIX_PATTERN = r"[a-z][a-z0-9-]{1,19}"
COMMIT_PATTERN = r"[0-9a-f]{40}"
SECURITY_GROUP_PATTERN = r"sg-[0-9a-f]{8,17}"
INSTANCE_PATTERN = r"[0-9]{1,20}"
DATASOURCE_PATTERN = r"[A-Za-z0-9_-]{1,128}"
SCHEMA_VERSION = 1
ORGANIZATION = "Framoryx"
INFRASTRUCTURE_REPOSITORY = ORGANIZATION + "/framoryx-infra-foundation"
PLATFORM_REPOSITORY = ORGANIZATION + "/framoryx-platform"
INVENTORY_SCHEMA = REPOSITORY / "kubernetes/inventory.schema.json"
INVENTORY_KEYS = [
    "schemaVersion",
    "infrastructure",
    "platform",
    "clusters",
    "namespaces",
    "grafana",
]


class Deadline:
    def __init__(self, seconds, clock=time.monotonic):
        self.clock = clock
        self.limit = clock() + seconds

    def seconds(self, cap):
        remaining = int(self.limit - self.clock())
        if remaining < 15:
            raise CloudError("Orçamento de tempo do bootstrap esgotado.")
        return max(10, min(cap, remaining - 5))


def load_json(path, name):
    try:
        document = json.loads(Path(path).read_text())
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise CloudError("Arquivo JSON ausente ou inválido: " + name) from None
    if not isinstance(document, dict):
        raise CloudError("Arquivo JSON deve conter um objeto: " + name)
    return document


def text(value, pattern, message):
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise CloudError(message)
    return value


def endpoint(value, region):
    parsed = urllib.parse.urlsplit(value if isinstance(value, str) else "")
    hostname = parsed.hostname or ""
    if (
        parsed.scheme != "https"
        or parsed.username
        or parsed.password
        or parsed.port not in (None, 443)
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        raise CloudError(
            "Endpoint Kubernetes deve ser HTTPS sem credenciais, caminho ou parâmetros."
        )
    if not re.fullmatch(
        r"[a-z0-9]+(?:[.-][a-z0-9]+)*\." + re.escape(region) + r"\.eks\.amazonaws\.com",
        hostname,
    ):
        raise CloudError(
            "Endpoint Kubernetes fora do domínio EKS da região configurada."
        )
    return "https://" + hostname


def certificate(value):
    try:
        decoded = (
            base64.b64decode(value, validate=True) if isinstance(value, str) else b""
        )
    except (binascii.Error, ValueError):
        decoded = b""
    if (
        not decoded.startswith(b"-----BEGIN CERTIFICATE-----")
        or b"-----END CERTIFICATE-----" not in decoded
    ):
        raise CloudError("Autoridade certificadora do cluster inválida.")
    return value


def otlp_url(value):
    url = cloud_url(value if isinstance(value, str) else "", "OTLP")
    if not re.fullmatch(r"https://otlp-gateway-[a-z0-9-]+\.grafana\.net/otlp", url):
        raise CloudError("Endpoint OTLP do Grafana Cloud inválido.")
    return url


def exact_keys(value, required, optional=(), name="inventário"):
    if not isinstance(value, dict):
        raise CloudError("Seção do inventário deve ser um objeto: " + name)
    keys = set(value)
    if not set(required) <= keys or keys - set(required) - set(optional):
        raise CloudError("Campos inesperados ou ausentes no inventário: " + name)
    return value


def source(value, repository, name):
    exact_keys(value, ["repository", "commit"], name=name)
    if value["repository"] != repository:
        raise CloudError("Repositório não autorizado no inventário: " + name)
    return {
        "repository": repository,
        "commit": text(value["commit"], COMMIT_PATTERN, "Commit inválido: " + name),
    }


def approved_namespaces(value, alias):
    if not isinstance(value, list) or not value:
        raise CloudError("Lista de namespaces vazia ou inválida: " + alias)
    names = [
        text(item, NAMESPACE_PATTERN, "Namespace inválido no cluster " + alias)
        for item in value
    ]
    if len(set(names)) != len(names):
        raise CloudError("Namespace duplicado no cluster " + alias)
    reserved = set(names) & RESERVED_NAMESPACES
    if reserved:
        raise CloudError(
            "Namespace reservado não pode receber workloads: "
            + ", ".join(sorted(reserved))
        )
    return sorted(names)


def validate_inventory(document):
    try:
        exact_keys(document, INVENTORY_KEYS)
        if (
            type(document["schemaVersion"]) is not int
            or document["schemaVersion"] != SCHEMA_VERSION
        ):
            raise CloudError("Versão do contrato de inventário não suportada.")
        infrastructure = exact_keys(
            document["infrastructure"],
            ["accountId", "region", "namePrefix", "source"],
            name="infrastructure",
        )
        account = text(
            infrastructure["accountId"],
            ACCOUNT_PATTERN,
            "Conta AWS inválida no inventário.",
        )
        region = text(
            infrastructure["region"], REGION_PATTERN, "Região AWS inválida no inventário."
        )
        prefix = text(
            infrastructure["namePrefix"],
            PREFIX_PATTERN,
            "Prefixo inválido no inventário.",
        )
        origin = source(
            infrastructure["source"], INFRASTRUCTURE_REPOSITORY, "infrastructure.source"
        )
        platform_source = source(document["platform"], PLATFORM_REPOSITORY, "platform")
        provisioned, namespaces = document["clusters"], document["namespaces"]
        if (
            not isinstance(provisioned, dict)
            or not isinstance(namespaces, dict)
            or not provisioned
            or set(provisioned) != set(namespaces)
        ):
            raise CloudError(
                "Clusters e namespaces aprovados divergem no inventário."
            )
        clusters = []
        for key in sorted(provisioned):
            text(key, NAME_PATTERN, "Alias de cluster inválido.")
            item = exact_keys(
                provisioned[key],
                [
                    "name",
                    "endpoint",
                    "certificate_authority_data",
                    "node_security_group_id",
                ],
                name="clusters." + key,
            )
            if item["name"] != prefix + "-" + key:
                raise CloudError("Nome EKS não corresponde ao prefixo e alias: " + key)
            clusters.append(
                {
                    "key": key,
                    "name": item["name"],
                    "endpoint": endpoint(item["endpoint"], region),
                    "certificate": certificate(item["certificate_authority_data"]),
                    "node_security_group_id": text(
                        item["node_security_group_id"],
                        SECURITY_GROUP_PATTERN,
                        "Security group dos nós inválido: " + key,
                    ),
                    "namespaces": approved_namespaces(namespaces[key], key),
                }
            )
        grafana = exact_keys(
            document["grafana"],
            ["otlp_url", "instance_id", "stack_url"],
            ["datasource_uids"],
            name="grafana",
        )
        datasource_uids = exact_keys(
            grafana.get("datasource_uids", {}),
            [],
            ["metrics", "logs", "traces"],
            name="grafana.datasource_uids",
        )
        for value in datasource_uids.values():
            text(value, DATASOURCE_PATTERN, "UID Grafana inválido.")
        return {
            "config": {
                "aws_account_id": account,
                "aws_region": region,
                "name_prefix": prefix,
            },
            "region": region,
            "repository": platform_source["repository"],
            "owner": ORGANIZATION,
            "commit": platform_source["commit"],
            "infrastructure": origin,
            "clusters": clusters,
            "grafana": {
                "otlp_url": otlp_url(grafana["otlp_url"]),
                "instance_id": text(
                    grafana["instance_id"],
                    INSTANCE_PATTERN,
                    "Identificador Grafana Cloud inválido.",
                ),
                "stack_url": cloud_url(
                    grafana["stack_url"]
                    if isinstance(grafana["stack_url"], str)
                    else "",
                    "stack",
                ),
                "datasource_uids": dict(datasource_uids),
            },
        }
    except (KeyError, TypeError, AttributeError):
        raise CloudError("Inventário incompleto ou com tipos inválidos.") from None


class HttpsOnlyRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        parsed = urllib.parse.urlsplit(new_url)
        if parsed.scheme != "https" or parsed.hostname not in DOWNLOAD_HOSTS:
            raise CloudError("Redirecionamento de download não permitido.")
        return super().redirect_request(
            request, response, code, message, headers, new_url
        )


def download(url, expected, target, opener=None):
    parsed = urllib.parse.urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.hostname not in DOWNLOAD_HOSTS
        or not re.fullmatch(r"[0-9a-f]{64}", expected)
    ):
        raise CloudError("Artefato sem origem HTTPS confiável ou checksum fixo.")
    opener = opener or urllib.request.build_opener(
        urllib.request.HTTPSHandler(), HttpsOnlyRedirect()
    )
    digest = hashlib.sha256()
    size = 0
    target = Path(target)
    try:
        with (
            opener.open(
                urllib.request.Request(
                    url, headers={"User-Agent": "framoryx-bootstrap"}
                ),
                timeout=60,
            ) as response,
            target.open("xb") as writer,
        ):
            while chunk := response.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_DOWNLOAD_BYTES:
                    raise CloudError("Artefato excede o tamanho permitido.")
                digest.update(chunk)
                writer.write(chunk)
    except (urllib.error.URLError, OSError, TimeoutError):
        target.unlink(missing_ok=True)
        raise CloudError(
            "Falha ao baixar artefato fixado: " + PurePosixPath(parsed.path).name
        ) from None
    if digest.hexdigest() != expected:
        target.unlink(missing_ok=True)
        raise CloudError(
            "Checksum divergente no artefato: " + PurePosixPath(parsed.path).name
        )
    target.chmod(0o600)
    return target


def install_tools(manifest, directory, fetch=download):
    if platform.system() != "Linux" or platform.machine() not in ("x86_64", "AMD64"):
        raise CloudError("O bootstrap exige executor Linux x86_64.")
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    helm, kubectl = manifest["tools"]["helm"], manifest["tools"]["kubectl"]
    archive = fetch(helm["url"], helm["sha256"], directory / "helm.tar.gz")
    with tarfile.open(archive, "r:gz") as source:
        member = source.getmember(helm["member"])
        if not member.isfile():
            raise CloudError("Pacote Helm inválido.")
        with (
            source.extractfile(member) as reader,
            (directory / "helm").open("xb") as writer,
        ):
            writer.write(reader.read())
    archive.unlink()
    fetch(kubectl["url"], kubectl["sha256"], directory / "kubectl")
    for name in ["helm", "kubectl"]:
        (directory / name).chmod(0o700)
    os.environ["PATH"] = str(directory) + os.pathsep + os.environ.get("PATH", "")
    event(
        "platform.kubernetes.tools.ready",
        message="Helm e kubectl fixados e verificados por checksum.",
        helm=helm["version"],
        kubectl=kubectl["version"],
    )


def secret_manifest(name, namespace, data, labels=None):
    metadata = {
        "name": name,
        "namespace": namespace,
        "labels": {"app.kubernetes.io/managed-by": FIELD_MANAGER, **(labels or {})},
    }
    return {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": metadata,
        "type": "Opaque",
        "data": {
            key: base64.b64encode(value.encode()).decode()
            for key, value in data.items()
        },
    }


def namespace_manifests(names):
    return {
        "apiVersion": "v1",
        "kind": "List",
        "items": [
            {
                "apiVersion": "v1",
                "kind": "Namespace",
                "metadata": {
                    "name": name,
                    "labels": {"app.kubernetes.io/managed-by": FIELD_MANAGER},
                },
            }
            for name in names
        ],
    }


def argocd_values(cluster):
    return {
        "configs": {
            "clusterCredentials": {
                cluster["key"]: {
                    "server": IN_CLUSTER_SERVER,
                    "namespaces": ",".join(cluster["namespaces"]),
                    "config": {"tlsClientConfig": {"insecure": False}},
                }
            }
        }
    }


def project_manifest(cluster, owner, kinds):
    return {
        "apiVersion": "argoproj.io/v1alpha1",
        "kind": "AppProject",
        "metadata": {
            "name": PROJECT,
            "namespace": ARGOCD_NAMESPACE,
            "labels": {"app.kubernetes.io/managed-by": FIELD_MANAGER},
        },
        "spec": {
            "description": "Implantação dos workloads de homologação no cluster "
            + cluster["key"]
            + ".",
            "sourceRepos": ["https://github.com/" + owner + "/*"],
            "destinations": [
                {"name": cluster["key"], "namespace": namespace}
                for namespace in cluster["namespaces"]
            ],
            "clusterResourceWhitelist": [],
            "clusterResourceBlacklist": [{"group": "*", "kind": "*"}],
            "namespaceResourceWhitelist": [
                {"group": group, "kind": kind} for group, kind in kinds
            ],
            "orphanedResources": {"warn": True},
        },
    }


def applicationset_manifest(cluster, owner, repository, versions):
    return {
        "apiVersion": "argoproj.io/v1alpha1",
        "kind": "ApplicationSet",
        "metadata": {
            "name": PROJECT,
            "namespace": ARGOCD_NAMESPACE,
            "labels": {"app.kubernetes.io/managed-by": FIELD_MANAGER},
        },
        "spec": {
            "goTemplate": True,
            "goTemplateOptions": ["missingkey=error"],
            "generators": [
                {
                    "matrix": {
                        "generators": [
                            {
                                "scmProvider": {
                                    "cloneProtocol": "https",
                                    "github": {
                                        "organization": owner,
                                        "allBranches": False,
                                        "tokenRef": {
                                            "secretName": "github-discovery",
                                            "key": "token",
                                        },
                                    },
                                    "filters": [
                                        {
                                            "labelMatch": "^framoryx-deploy$",
                                            "pathsExist": ["deploy/config.yaml"],
                                        }
                                    ],
                                }
                            },
                            {
                                "git": {
                                    "repoURL": "{{ .url }}",
                                    "revision": "{{ .sha }}",
                                    "files": [{"path": "deploy/config.yaml"}],
                                }
                            },
                        ]
                    },
                    "selector": {
                        "matchLabels": {
                            "deployment.enabled": "true",
                            "deployment.cluster": cluster["key"],
                        },
                        "matchExpressions": [
                            {
                                "key": "deployment.namespace",
                                "operator": "In",
                                "values": list(cluster["namespaces"]),
                            },
                            {
                                "key": "template.version",
                                "operator": "In",
                                "values": list(versions),
                            },
                        ],
                    },
                }
            ],
            "template": {
                "metadata": {
                    "name": '{{ printf "%s-%s-hml" (.repository | normalize | trunc 35) (.repository | sha256sum | trunc 8) }}',
                    "labels": {"app.kubernetes.io/managed-by": FIELD_MANAGER},
                },
                "spec": {
                    "project": PROJECT,
                    "sources": [
                        {
                            "repoURL": "https://github.com/" + repository + ".git",
                            "targetRevision": "workload-{{ .template.version }}",
                            "path": "charts/workload",
                            "helm": {
                                "releaseName": "{{ .application.name }}",
                                "valueFiles": ["$values/deploy/config.yaml"],
                            },
                        },
                        {
                            "repoURL": "{{ .url }}",
                            "targetRevision": "{{ .sha }}",
                            "ref": "values",
                        },
                    ],
                    "destination": {
                        "name": cluster["key"],
                        "namespace": "{{ .deployment.namespace }}",
                    },
                    "syncPolicy": {
                        "syncOptions": [
                            "FailOnSharedResource=true",
                            "CreateNamespace=false",
                        ]
                    },
                },
            },
            "syncPolicy": {
                "preserveResourcesOnDeletion": True,
                "applicationsSync": "create-update",
            },
        },
    }


def observability_values(template, cluster_name, url):
    text(
        cluster_name,
        r"[a-z][a-z0-9-]{1,99}",
        "Nome de cluster inválido para observabilidade.",
    )
    rendered = template.replace("${CLUSTER_NAME}", cluster_name).replace(
        "${GRAFANA_CLOUD_OTLP_URL}", otlp_url(url)
    )
    if "${" in rendered:
        raise CloudError("Valores de observabilidade contêm marcadores não resolvidos.")
    return rendered


def chart_crds(archive, directory):
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    written = []
    with tarfile.open(archive, "r:gz") as source:
        for member in source.getmembers():
            path = PurePosixPath(member.name)
            if (
                member.isfile()
                and "crds" in path.parts[:-1]
                and path.suffix in (".yaml", ".yml")
                and not path.is_absolute()
                and ".." not in path.parts
            ):
                target = directory / ("%02d-" % len(written) + path.name)
                with source.extractfile(member) as reader, target.open("xb") as writer:
                    writer.write(reader.read())
                written.append(target)
    if not written:
        raise CloudError("Chart de observabilidade sem CRDs esperadas.")
    return written


def canary_payloads(cluster_name, run_id, trace_id, span_id, now_ns):
    resource = {
        "attributes": [
            attribute("service.name", CANARY_SERVICE),
            attribute("k8s.cluster.name", cluster_name),
            attribute("cluster", cluster_name),
        ]
    }
    scope = {"name": "framoryx.platform.validation", "version": "1"}
    start, end = str(now_ns - 1_000_000_000), str(now_ns)
    metric = {
        "name": CANARY_METRIC,
        "description": "Canário de validação da plataforma",
        "sum": {
            "aggregationTemporality": 2,
            "isMonotonic": True,
            "dataPoints": [
                {
                    "attributes": [attribute("cluster", cluster_name)],
                    "startTimeUnixNano": start,
                    "timeUnixNano": end,
                    "asInt": "1",
                }
            ],
        },
    }
    body = json.dumps(
        {
            "runId": run_id,
            "traceId": trace_id,
            "message": "Canário de validação da plataforma",
        },
        separators=(",", ":"),
    )
    log = {
        "timeUnixNano": end,
        "observedTimeUnixNano": end,
        "severityNumber": 9,
        "severityText": "INFO",
        "body": {"stringValue": body},
        "traceId": trace_id,
        "spanId": span_id,
        "attributes": [attribute("run.id", run_id)],
    }
    span = {
        "traceId": trace_id,
        "spanId": span_id,
        "name": "framoryx.platform.canary",
        "kind": 1,
        "startTimeUnixNano": start,
        "endTimeUnixNano": end,
        "attributes": [attribute("run.id", run_id)],
        "status": {"code": 1},
    }
    return {
        "/v1/metrics": {
            "resourceMetrics": [
                {
                    "resource": resource,
                    "scopeMetrics": [{"scope": scope, "metrics": [metric]}],
                }
            ]
        },
        "/v1/logs": {
            "resourceLogs": [
                {
                    "resource": resource,
                    "scopeLogs": [{"scope": scope, "logRecords": [log]}],
                }
            ]
        },
        "/v1/traces": {
            "resourceSpans": [
                {
                    "resource": resource,
                    "scopeSpans": [{"scope": scope, "spans": [span]}],
                }
            ]
        },
    }


def attribute(key, value):
    return {"key": key, "value": {"stringValue": value}}


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def stop_process(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)


@contextlib.contextmanager
def port_forward(
    cluster, timeout=30, spawn=subprocess.Popen, connect=socket.create_connection
):
    port = free_port()
    process = spawn(
        [
            "kubectl",
            "port-forward",
            "service/" + OTLP_SERVICE,
            "%d:%d" % (port, OTLP_PORT),
            "--namespace",
            OBSERVABILITY_NAMESPACE,
            "--address",
            "127.0.0.1",
            "--kubeconfig",
            str(cluster.kubeconfig),
            "--context",
            cluster.key,
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        limit = time.monotonic() + timeout
        while True:
            if process.poll() is not None:
                raise CloudError(
                    "Encaminhamento temporário para o coletor OTLP encerrou inesperadamente."
                )
            try:
                connect(("127.0.0.1", port), timeout=1).close()
                break
            except OSError:
                if time.monotonic() >= limit:
                    raise CloudError(
                        "Encaminhamento temporário para o coletor OTLP não ficou pronto."
                    ) from None
                time.sleep(0.5)
        event(
            "platform.canary.forward.ready",
            message="Encaminhamento local temporário ativo para o coletor OTLP.",
            cluster=cluster.key,
        )
        yield port
    finally:
        stop_process(process)
        event(
            "platform.canary.forward.stopped",
            message="Encaminhamento local encerrado.",
            cluster=cluster.key,
        )


def send_otlp(port, payloads, opener=None):
    opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for path, payload in payloads.items():
        request = urllib.request.Request(
            "http://127.0.0.1:%d%s" % (port, path),
            data=json.dumps(payload).encode(),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with opener.open(request, timeout=15) as response:
                if not 200 <= response.status < 300:
                    raise CloudError("Coletor OTLP recusou o canário: " + path)
        except (urllib.error.URLError, OSError, TimeoutError):
            raise CloudError("Falha ao enviar canário OTLP: " + path) from None


class Cluster:
    def __init__(self, spec, directory, deadline):
        self.key = spec["key"]
        self.name = spec["name"]
        self.spec = spec
        self.kubeconfig = Path(directory) / (self.key + ".kubeconfig")
        self.deadline = deadline

    def kubectl(self, *args, data=None, timeout=120, check=True):
        return run(
            [
                "kubectl",
                *args,
                "--kubeconfig",
                str(self.kubeconfig),
                "--context",
                self.key,
            ],
            data=data,
            timeout=self.deadline.seconds(timeout),
            check=check,
        )

    def helm(self, *args, timeout=600):
        limit = self.deadline.seconds(timeout + 60)
        return run(
            [
                "helm",
                *args,
                "--kubeconfig",
                str(self.kubeconfig),
                "--kube-context",
                self.key,
                "--timeout",
                "%ds" % max(10, limit - 60),
            ],
            timeout=limit,
        )

    def apply(self, document):
        return self.kubectl(
            "apply",
            "--server-side",
            "--field-manager",
            FIELD_MANAGER,
            "-f",
            "-",
            "-o",
            "name",
            data=json.dumps(document).encode(),
        )


def prepare_kubeconfig(cluster, region):
    run(
        [
            "aws",
            "eks",
            "update-kubeconfig",
            "--name",
            cluster.name,
            "--region",
            region,
            "--kubeconfig",
            str(cluster.kubeconfig),
            "--alias",
            cluster.key,
            "--user-alias",
            cluster.key,
        ],
        timeout=cluster.deadline.seconds(60),
    )
    cluster.kubeconfig.chmod(0o600)
    view = json.loads(cluster.kubectl("config", "view", "--raw", "-o", "json").stdout)
    verify_kubeconfig(view, cluster, region)
    cluster.kubectl("get", "--raw=/readyz", timeout=60)
    event(
        "platform.kubernetes.access.ready",
        message="Acesso privado ao cluster verificado com kubeconfig dedicado.",
        cluster=cluster.key,
    )


def verify_kubeconfig(view, cluster, region):
    try:
        contexts = {item["name"]: item["context"] for item in view["contexts"]}
        clusters = {item["name"]: item["cluster"] for item in view["clusters"]}
        users = {item["name"]: item["user"] for item in view["users"]}
        context = contexts[cluster.key]
        target, user = clusters[context["cluster"]], users[context["user"]]
        execution = user["exec"]
        arguments = execution.get("args") or []
    except (KeyError, TypeError):
        raise CloudError("Kubeconfig gerado com estrutura inesperada.") from None
    if (
        len(contexts) != 1
        or target.get("server") != cluster.spec["endpoint"]
        or target.get("certificate-authority-data") != cluster.spec["certificate"]
        or target.get("insecure-skip-tls-verify")
    ):
        raise CloudError("Kubeconfig não corresponde ao endpoint e à CA do inventário.")
    expected = [
        "--region",
        region,
        "eks",
        "get-token",
        "--cluster-name",
        cluster.name,
        "--output",
        "json",
    ]
    if (
        execution.get("command") != "aws"
        or execution.get("env")
        or set(user) != {"exec"}
        or arguments != expected
    ):
        raise CloudError("Kubeconfig contém credencial ou comando não permitido.")


def install_metrics_server(cluster, manifest):
    content = Path(manifest).read_text()
    if "--kubelet-insecure-tls" in content:
        raise CloudError(
            "Manifesto do metrics-server desativa a verificação TLS do kubelet."
        )
    cluster.kubectl(
        "apply",
        "--server-side",
        "--field-manager",
        FIELD_MANAGER,
        "-f",
        str(manifest),
        "-o",
        "name",
    )
    cluster.kubectl(
        "rollout",
        "status",
        "deployment/metrics-server",
        "--namespace",
        "kube-system",
        "--timeout=300s",
        timeout=330,
    )
    cluster.kubectl(
        "wait",
        "--for=condition=Available",
        "apiservice/v1beta1.metrics.k8s.io",
        "--timeout=180s",
        timeout=210,
    )
    event(
        "platform.kubernetes.metrics.ready",
        message="metrics-server disponível para HPA.",
        cluster=cluster.key,
    )


def namespaced_kinds(cluster):
    available = set(
        cluster.kubectl("api-resources", "--namespaced=true", "-o", "name")
        .stdout.decode()
        .split()
    )
    return BASE_KINDS + [
        kind for name, kind in OPTIONAL_KINDS.items() if name in available
    ]


def install_argocd(cluster, inventory, chart, directory, versions, tokens):
    owner = inventory["owner"]
    cluster.apply(
        secret_manifest(
            "github-discovery",
            ARGOCD_NAMESPACE,
            {"token": tokens["GITHUB_DISCOVERY_TOKEN"]},
            {"argocd.argoproj.io/secret-type": "scm-creds"},
        )
    )
    cluster.apply(
        secret_manifest(
            "github-repository-credentials",
            ARGOCD_NAMESPACE,
            {
                "type": "git",
                "url": "https://github.com/" + owner,
                "username": "framoryx-discovery",
                "password": tokens["GITHUB_DISCOVERY_TOKEN"],
            },
            {"argocd.argoproj.io/secret-type": "repo-creds"},
        )
    )
    values = Path(directory) / (cluster.key + "-argocd.json")
    private_json(values, argocd_values(cluster.spec))
    cluster.helm(
        "upgrade",
        "--install",
        "argocd",
        str(chart),
        "--namespace",
        ARGOCD_NAMESPACE,
        "--values",
        str(ARGOCD_VALUES),
        "--values",
        str(values),
        "--wait",
        timeout=600,
    )
    cluster.apply(project_manifest(cluster.spec, owner, namespaced_kinds(cluster)))
    cluster.apply(
        applicationset_manifest(cluster.spec, owner, inventory["repository"], versions)
    )
    event(
        "platform.kubernetes.gitops.ready",
        message="Argo CD local, projeto restrito e descoberta por topic configurados, sem sincronização automática.",
        cluster=cluster.key,
        namespaces=cluster.spec["namespaces"],
    )


def secret_changed(cluster, name, namespace, data):
    result = cluster.kubectl(
        "get", "secret", name, "--namespace", namespace, "-o", "json", check=False
    )
    if result.returncode:
        return None
    try:
        current = json.loads(result.stdout).get("data") or {}
    except (ValueError, AttributeError):
        return True
    return any(
        current.get(key) != base64.b64encode(value.encode()).decode()
        for key, value in data.items()
    )


def collector_uid(cluster):
    result = cluster.kubectl(
        "get",
        COLLECTOR_RESOURCE,
        COLLECTOR_INSTANCE,
        "--namespace",
        OBSERVABILITY_NAMESPACE,
        "-o",
        "json",
        check=False,
    )
    if result.returncode:
        return None
    document = json.loads(result.stdout)
    uid = document["metadata"]["uid"]
    if (
        document.get("kind") != "Alloy"
        or document["metadata"].get("name") != COLLECTOR_INSTANCE
        or not isinstance(uid, str)
        or not uid
    ):
        raise CloudError("Recurso Alloy do coletor com identidade inesperada.")
    return uid


def collector_workloads(cluster, uid):
    document = json.loads(
        cluster.kubectl(
            "get",
            "deployment,statefulset,daemonset",
            "--namespace",
            OBSERVABILITY_NAMESPACE,
            "-o",
            "json",
        ).stdout
    )
    selected = []
    for item in document.get("items", []):
        references = item.get("metadata", {}).get("ownerReferences") or []
        if item.get("kind") in WORKLOAD_RESOURCES and any(
            reference.get("uid") == uid
            and reference.get("kind") == "Alloy"
            and reference.get("controller") is True
            for reference in references
        ):
            selected.append(
                WORKLOAD_RESOURCES[item["kind"]] + "/" + item["metadata"]["name"]
            )
    return sorted(selected)


def await_collector(cluster, timeout=300, sleep=time.sleep):
    limit = time.monotonic() + cluster.deadline.seconds(timeout)
    while time.monotonic() < limit:
        uid = collector_uid(cluster)
        workloads = collector_workloads(cluster, uid) if uid else []
        if workloads:
            return workloads
        sleep(5)
    raise CloudError("Coletor Alloy não foi criado pelo operador no prazo.")


def install_observability(cluster, inventory, chart, directory, tokens):
    data = {
        "instance-id": inventory["grafana"]["instance_id"],
        "token": tokens["GRAFANA_CLOUD_TOKEN"],
    }
    changed = secret_changed(cluster, "grafana-cloud", OBSERVABILITY_NAMESPACE, data)
    cluster.apply(secret_manifest("grafana-cloud", OBSERVABILITY_NAMESPACE, data))
    crds = []
    for path in chart_crds(chart, Path(directory) / (cluster.key + "-crds")):
        output = cluster.kubectl(
            "apply",
            "--server-side",
            "--force-conflicts",
            "--field-manager",
            FIELD_MANAGER,
            "-f",
            str(path),
            "-o",
            "name",
        ).stdout.decode()
        crds.extend(
            line
            for line in output.split()
            if line.startswith("customresourcedefinition")
        )
    if not crds:
        raise CloudError("CRDs de observabilidade não foram aplicadas.")
    cluster.kubectl(
        "wait", "--for=condition=Established", *crds, "--timeout=120s", timeout=150
    )
    values = Path(directory) / (cluster.key + "-observability.yaml")
    descriptor = os.open(values, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w") as target:
        target.write(
            observability_values(
                OBSERVABILITY_VALUES.read_text(),
                cluster.name,
                inventory["grafana"]["otlp_url"],
            )
        )
    cluster.helm(
        "upgrade",
        "--install",
        OBSERVABILITY_RELEASE,
        str(chart),
        "--namespace",
        OBSERVABILITY_NAMESPACE,
        "--values",
        str(values),
        "--skip-crds",
        "--wait",
        timeout=600,
    )
    workloads = await_collector(cluster)
    if changed:
        for workload in workloads:
            cluster.kubectl(
                "rollout", "restart", workload, "--namespace", OBSERVABILITY_NAMESPACE
            )
        event(
            "platform.observability.credentials.reloaded",
            message="Credencial alterada; coletor reiniciado para recarregar variáveis.",
            cluster=cluster.key,
        )
    output = cluster.kubectl(
        "get",
        "deployment,statefulset,daemonset",
        "--namespace",
        OBSERVABILITY_NAMESPACE,
        "-o",
        "name",
    ).stdout.decode()
    for workload in [line for line in output.split() if line]:
        cluster.kubectl(
            "rollout",
            "status",
            workload,
            "--namespace",
            OBSERVABILITY_NAMESPACE,
            "--timeout=300s",
            timeout=330,
        )
    cluster.kubectl(
        "get",
        "service",
        OTLP_SERVICE,
        "--namespace",
        OBSERVABILITY_NAMESPACE,
        "-o",
        "name",
    )
    event(
        "platform.observability.ready",
        message="Coletor e serviços de observabilidade prontos com receptor OTLP interno.",
        cluster=cluster.key,
    )


def run_canary(cluster, deadline, forward=port_forward, sender=send_otlp, runner=run):
    run_id = str(uuid.uuid4())
    trace_id = secrets.token_hex(16)
    while trace_id == "0" * 32:
        trace_id = secrets.token_hex(16)
    span_id = secrets.token_hex(8)
    while span_id == "0" * 16:
        span_id = secrets.token_hex(8)
    with forward(cluster) as port:
        sender(
            port,
            canary_payloads(cluster.name, run_id, trace_id, span_id, time.time_ns()),
        )
    event(
        "platform.canary.sent",
        message="Canário OTLP enviado ao coletor interno.",
        cluster=cluster.key,
        runId=run_id,
        traceId=trace_id,
    )
    limit = deadline.seconds(360)
    runner(
        [
            sys.executable,
            str(GRAFANA_SCRIPT),
            "verify",
            "--cluster",
            cluster.name,
            "--trace-id",
            trace_id,
            "--run-id",
            run_id,
            "--timeout",
            str(max(30, min(300, limit - 30))),
        ],
        timeout=limit,
    )
    event(
        "platform.canary.verified",
        message="Métricas, logs e trace confirmados no Grafana Cloud.",
        cluster=cluster.key,
        runId=run_id,
    )


def interrupt(number, frame):
    raise KeyboardInterrupt()


def bootstrap(inventory_path, deadline):
    inventory = validate_inventory(load_json(inventory_path, "inventário"))
    tokens = {name: required(name) for name in SECRET_VARIABLES}
    manifest = load_json(CHARTS, "kubernetes/charts.json")
    grafana_chart = load_json(OBSERVABILITY_CHARTS, "observability/charts.json")[
        "k8s-monitoring"
    ]
    versions = manifest["workloadTemplateVersions"]
    if (
        not isinstance(versions, list)
        or not versions
        or any(
            not isinstance(item, str)
            or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", item)
            for item in versions
        )
    ):
        raise CloudError("Versões de template de workload inválidas.")
    account_check(inventory["config"])
    with tempfile.TemporaryDirectory(prefix="framoryx-kubernetes-") as temporary:
        temporary = Path(temporary)
        os.chmod(temporary, 0o700)
        for name in ["HELM_CACHE_HOME", "HELM_CONFIG_HOME", "HELM_DATA_HOME"]:
            os.environ[name] = str(temporary / "helm" / name.lower())
        os.environ["KUBECONFIG"] = str(temporary / "empty.kubeconfig")
        install_tools(manifest, temporary / "bin")
        artifacts = temporary / "artifacts"
        artifacts.mkdir(mode=0o700)
        argocd_chart = download(
            manifest["artifacts"]["argo-cd"]["url"],
            manifest["artifacts"]["argo-cd"]["sha256"],
            artifacts / "argo-cd.tgz",
        )
        metrics_manifest = download(
            manifest["artifacts"]["metrics-server"]["url"],
            manifest["artifacts"]["metrics-server"]["sha256"],
            artifacts / "metrics-server.yaml",
        )
        observability_chart = download(
            grafana_chart["url"],
            grafana_chart["sha256"],
            artifacts / "k8s-monitoring.tgz",
        )
        clusters = [
            Cluster(spec, temporary, deadline) for spec in inventory["clusters"]
        ]
        for cluster in clusters:
            event(
                "platform.kubernetes.cluster.started",
                message="Bootstrap do cluster iniciado.",
                cluster=cluster.key,
                name=cluster.name,
            )
            prepare_kubeconfig(cluster, inventory["region"])
            cluster.apply(
                namespace_manifests(
                    sorted(
                        set(cluster.spec["namespaces"])
                        | {ARGOCD_NAMESPACE, OBSERVABILITY_NAMESPACE}
                    )
                )
            )
            install_metrics_server(cluster, metrics_manifest)
            install_argocd(
                cluster, inventory, argocd_chart, temporary, versions, tokens
            )
            install_observability(
                cluster, inventory, observability_chart, temporary, tokens
            )
        os.environ["GRAFANA_CLOUD_STACK_URL"] = inventory["grafana"]["stack_url"]
        for signal, uid in inventory["grafana"]["datasource_uids"].items():
            os.environ["GRAFANA_CLOUD_" + signal.upper() + "_DATASOURCE_UID"] = uid
        run(
            [sys.executable, str(GRAFANA_SCRIPT), "publish"],
            timeout=deadline.seconds(120),
        )
        for cluster in clusters:
            run_canary(cluster, deadline)
    event(
        "platform.kubernetes.bootstrap.completed",
        message="Bootstrap Kubernetes concluído; arquivos temporários removidos.",
        clusters=[item["key"] for item in inventory["clusters"]],
    )


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Bootstrap Kubernetes da homologação executado dentro da VPC."
    )
    parser.add_argument("--inventory", required=True)
    args = parser.parse_args(argv)
    previous = {
        number: signal.signal(number, interrupt)
        for number in (signal.SIGTERM, signal.SIGINT)
    }
    try:
        bootstrap(args.inventory, Deadline(TOTAL_BUDGET_SECONDS))
    except CloudError as error:
        event("platform.kubernetes.bootstrap.failed", message=str(error))
        return 1
    except KeyboardInterrupt:
        event(
            "platform.kubernetes.bootstrap.failed",
            message="Bootstrap interrompido; encaminhamentos e arquivos temporários encerrados.",
        )
        return 1
    except (KeyError, ValueError, TypeError, OSError, tarfile.TarError):
        event(
            "platform.kubernetes.bootstrap.failed",
            message="Resposta, artefato ou configuração com formato inesperado.",
        )
        return 1
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)
    return 0


if __name__ == "__main__":
    sys.exit(main())
