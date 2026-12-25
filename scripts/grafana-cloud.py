#!/usr/bin/env python3
import argparse
import base64
import copy
import http.client
import json
import math
import os
from pathlib import Path
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

REPOSITORY = Path(__file__).resolve().parents[1]
DASHBOARD = REPOSITORY / "observability/dashboards/framoryx-hml.json"
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
DATASOURCES = {"metrics": "prometheus", "logs": "loki", "traces": "tempo"}


class ValidationError(Exception):
    pass


class APIError(ValidationError):
    def __init__(self, message, retryable=False):
        super().__init__(message)
        self.retryable = retryable


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


def stack_url(value):
    try:
        parsed = urllib.parse.urlsplit(value)
        if parsed.port not in (None, 443):
            raise ValueError()
        hostname = parsed.hostname or ""
        if (
            parsed.scheme != "https"
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or parsed.path not in ("", "/")
        ):
            raise ValueError()
        if not re.fullmatch(
            r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.grafana\.net", hostname
        ):
            raise ValueError()
        if any(character.isspace() for character in value):
            raise ValueError()
    except (ValueError, TypeError):
        raise ValidationError(
            "GRAFANA_CLOUD_STACK_URL deve ser a origem HTTPS da stack grafana.net, sem credenciais, caminho ou parâmetros."
        ) from None
    return "https://" + hostname


def credential(value):
    if (
        not isinstance(value, str)
        or not 8 <= len(value) <= 8192
        or not value.isascii()
        or any(
            character.isspace() or ord(character) < 33 or ord(character) == 127
            for character in value
        )
    ):
        raise ValidationError("GRAFANA_CLOUD_API_TOKEN ausente ou inválido.")
    return value


class Client:
    def __init__(self, url, token, *, opener=None, deadline=None):
        self.url = stack_url(url)
        self.token = credential(token)
        self.opener = opener or urllib.request.build_opener(NoRedirect())
        self.deadline = deadline

    def request(self, method, path, body=None):
        if not path.startswith("/api/") or path.startswith("//"):
            raise ValidationError("Rota de API não permitida.")
        timeout = (
            10.0
            if self.deadline is None
            else min(10.0, self.deadline - time.monotonic())
        )
        if timeout <= 0:
            raise APIError(
                "Prazo de consulta do Grafana Cloud esgotado.", retryable=True
            )
        request = urllib.request.Request(
            self.url + path,
            method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={
                "Authorization": "Bearer " + self.token,
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
        )
        try:
            with self.opener.open(request, timeout=timeout) as response:
                if not 200 <= response.status < 300:
                    raise APIError("Resposta inesperada da API Grafana Cloud.")
                payload = response.read(MAX_RESPONSE_BYTES + 1)
                if len(payload) > MAX_RESPONSE_BYTES:
                    raise APIError("Resposta da API Grafana Cloud excedeu o limite.")
                if not payload:
                    return None
                return json.loads(payload)
        except urllib.error.HTTPError as error:
            error.close()
            raise APIError(
                "API Grafana Cloud respondeu HTTP " + str(error.code) + ".",
                retryable=error.code == 404
                or error.code == 429
                or 500 <= error.code < 600,
            ) from None
        except (
            urllib.error.URLError,
            TimeoutError,
            OSError,
            http.client.HTTPException,
        ):
            raise APIError(
                "Falha de transporte ao consultar Grafana Cloud.", retryable=True
            ) from None
        except (UnicodeError, json.JSONDecodeError):
            raise APIError("Resposta JSON inválida da API Grafana Cloud.") from None


def source_selection(client):
    document = client.request("GET", "/api/datasources")
    if not isinstance(document, list) or any(
        not isinstance(item, dict) for item in document
    ):
        raise APIError("Inventário de fontes de dados inválido.")
    selected = {}
    for signal, source_type in DATASOURCES.items():
        override = os.environ.get("GRAFANA_CLOUD_" + signal.upper() + "_DATASOURCE_UID")
        options = [
            item
            for item in document
            if item.get("type") == source_type and isinstance(item.get("uid"), str)
        ]
        if override:
            options = [item for item in options if item["uid"] == override]
        elif len(options) > 1:
            preferred = [item for item in options if item.get("isDefault") is True]
            if len(preferred) != 1:
                preferred = [
                    item
                    for item in options
                    if str(item.get("name", "")).startswith("grafanacloud-")
                ]
            if len(preferred) == 1:
                options = preferred
        if len(options) != 1 or not re.fullmatch(
            r"[A-Za-z0-9_-]{1,128}", options[0]["uid"]
        ):
            raise ValidationError(
                "Configure uma fonte inequívoca em GRAFANA_CLOUD_"
                + signal.upper()
                + "_DATASOURCE_UID."
            )
        selected[signal] = options[0]
    return selected


def publish(client, path=DASHBOARD):
    try:
        document = json.loads(Path(path).read_text())
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise ValidationError("Dashboard versionado ausente ou inválido.") from None
    if (
        not isinstance(document, dict)
        or document.get("uid") != "framoryx-hml"
        or not isinstance(document.get("panels"), list)
    ):
        raise ValidationError("Dashboard versionado incompatível.")
    document = copy.deepcopy(document)
    sources = source_selection(client)
    for variable in document.get("templating", {}).get("list", []):
        if variable.get("name") in sources:
            source = sources[variable["name"]]
            variable["current"] = {
                "text": source.get("name", source["uid"]),
                "value": source["uid"],
            }
    document["id"] = None
    document["version"] = 0
    response = client.request(
        "POST",
        "/api/dashboards/db",
        {
            "dashboard": document,
            "overwrite": True,
            "message": "Atualizar painel versionado de homologação",
        },
    )
    if (
        not isinstance(response, dict)
        or response.get("status") != "success"
        or response.get("uid") != document["uid"]
    ):
        raise APIError("Publicação do dashboard não foi reconhecida.")


def metric_found(document):
    if not isinstance(document, dict) or document.get("status") != "success":
        return False
    data = document.get("data")
    if (
        not isinstance(data, dict)
        or data.get("resultType") != "vector"
        or not isinstance(data.get("result"), list)
    ):
        return False
    for item in data["result"]:
        if not isinstance(item, dict):
            continue
        value = item.get("value")
        try:
            count = (
                float(value[1]) if isinstance(value, list) and len(value) == 2 else 0
            )
            if math.isfinite(count) and count > 0:
                return True
        except (ValueError, TypeError):
            pass
    return False


def log_found(document, run_id, trace_id):
    if not isinstance(document, dict) or document.get("status") != "success":
        return False
    data = document.get("data")
    if (
        not isinstance(data, dict)
        or data.get("resultType") != "streams"
        or not isinstance(data.get("result"), list)
    ):
        return False
    for stream in data["result"]:
        if not isinstance(stream, dict):
            continue
        for value in stream.get("values", []):
            if (
                not isinstance(value, list)
                or len(value) != 2
                or not isinstance(value[1], str)
            ):
                continue
            try:
                line = json.loads(value[1])
            except (ValueError, TypeError):
                continue
            if (
                isinstance(line, dict)
                and line.get("runId") == run_id
                and line.get("traceId") == trace_id
            ):
                return True
    return False


def trace_found(value, run_id, trace_id=None):
    if isinstance(value, dict):
        spans = value.get("spans")
        if isinstance(spans, list):
            for span in spans:
                if not isinstance(span, dict) or not isinstance(
                    span.get("attributes"), list
                ):
                    continue
                observed = span.get("traceId")
                if trace_id is not None and observed != trace_id:
                    try:
                        if (
                            not isinstance(observed, str)
                            or base64.b64decode(observed, validate=True).hex()
                            != trace_id
                        ):
                            continue
                    except (ValueError, TypeError):
                        continue
                if any(
                    isinstance(attribute, dict)
                    and attribute.get("key") == "run.id"
                    and attribute.get("value") == {"stringValue": run_id}
                    for attribute in span["attributes"]
                ):
                    return True
        return any(trace_found(item, run_id, trace_id) for item in value.values())
    if isinstance(value, list):
        return any(trace_found(item, run_id, trace_id) for item in value)
    return False


def verify(client, cluster, trace_id, run_id, timeout=120):
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,98}[a-z0-9]|[a-z0-9]", cluster):
        raise ValidationError("Nome de cluster inválido.")
    if not re.fullmatch(r"[0-9a-f]{32}", trace_id) or trace_id == "0" * 32:
        raise ValidationError("Identificador do trace inválido.")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}", run_id):
        raise ValidationError("Identificador da validação inválido.")
    if not 1 <= timeout <= 600:
        raise ValidationError("Prazo de validação deve estar entre 1 e 600 segundos.")
    client.deadline = time.monotonic() + timeout
    sources = source_selection(client)
    suffix = {
        name: "/api/datasources/proxy/uid/" + urllib.parse.quote(source["uid"], safe="")
        for name, source in sources.items()
    }
    metric_query = (
        "framoryx_app_platform_canary_total{cluster=" + json.dumps(cluster) + "}"
    )
    log_query = (
        "{k8s_cluster_name="
        + json.dumps(cluster)
        + "} | json | runId="
        + json.dumps(run_id)
    )
    received = {"metrics": False, "logs": False, "traces": False}
    while time.monotonic() < client.deadline:
        try:
            if not received["metrics"]:
                received["metrics"] = metric_found(
                    client.request(
                        "GET",
                        suffix["metrics"]
                        + "/api/v1/query?"
                        + urllib.parse.urlencode({"query": metric_query}),
                    )
                )
            if not received["logs"]:
                now = time.time_ns()
                received["logs"] = log_found(
                    client.request(
                        "GET",
                        suffix["logs"]
                        + "/loki/api/v1/query_range?"
                        + urllib.parse.urlencode(
                            {
                                "query": log_query,
                                "start": str(now - 30 * 60 * 1_000_000_000),
                                "end": str(now),
                                "limit": "100",
                                "direction": "backward",
                            }
                        ),
                    ),
                    run_id,
                    trace_id,
                )
            if not received["traces"]:
                received["traces"] = trace_found(
                    client.request("GET", suffix["traces"] + "/api/traces/" + trace_id),
                    run_id,
                    trace_id,
                )
            if all(received.values()):
                return
        except APIError as error:
            if not error.retryable:
                raise
        remaining = client.deadline - time.monotonic()
        if remaining > 0:
            time.sleep(min(2, remaining))
    missing = ", ".join(signal for signal, found in received.items() if not found)
    raise ValidationError(
        "Prazo esgotado sem evidência do canário no Grafana Cloud: " + missing + "."
    )


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Publicar painel e comprovar ingestão no Grafana Cloud."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("publish")
    verifier = commands.add_parser("verify")
    verifier.add_argument("--cluster", required=True)
    verifier.add_argument("--trace-id", required=True)
    verifier.add_argument("--run-id", required=True)
    verifier.add_argument("--timeout", type=int, default=120)
    args = parser.parse_args(argv)
    try:
        client = Client(
            os.environ.get("GRAFANA_CLOUD_STACK_URL", ""),
            os.environ.get("GRAFANA_CLOUD_API_TOKEN", ""),
        )
        if args.command == "publish":
            publish(client)
            print("Dashboard de homologação publicado no Grafana Cloud.")
        else:
            verify(client, args.cluster, args.trace_id, args.run_id, args.timeout)
            print("Métricas, logs e trace do canário confirmados no Grafana Cloud.")
    except ValidationError as error:
        print("Validação Grafana Cloud reprovada: " + str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
