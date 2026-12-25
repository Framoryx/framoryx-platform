import base64
import json
import os
from pathlib import Path
import re
import subprocess
import time
from urllib.parse import urlsplit


class CloudError(Exception):
    pass


def event(name, **fields):
    print(
        json.dumps(
            {
                "event": name,
                "message": fields.pop("message", "Operação da plataforma"),
                **fields,
            },
            ensure_ascii=False,
        ),
        flush=True,
    )


def redact(text):
    for name, value in os.environ.items():
        if (
            value
            and len(value) >= 8
            and any(
                part in name
                for part in ["TOKEN", "PASSWORD", "SECRET_ACCESS_KEY", "ACCESS_KEY_ID"]
            )
        ):
            for candidate in [value, base64.b64encode(value.encode()).decode()]:
                text = text.replace(candidate, "[redigido]")
    return text


def run(args, *, data=None, timeout=900, check=True):
    started = time.monotonic()
    try:
        result = subprocess.run(
            args,
            input=data,
            capture_output=True,
            timeout=timeout,
            env=dict(os.environ, AWS_PAGER="", TF_IN_AUTOMATION="1"),
        )
    except (OSError, subprocess.TimeoutExpired):
        raise CloudError(
            "Não foi possível concluir a operação: " + Path(args[0]).name
        ) from None
    operation = " ".join(args[:2])
    if check and result.returncode:
        detail = redact(result.stderr.decode(errors="replace"))[-3000:]
        event(
            "platform.command.failed",
            operation=operation,
            exitCode=result.returncode,
            message=detail,
        )
        raise CloudError("Operação reprovada: " + operation)
    event(
        "platform.command.completed",
        operation=operation,
        durationMs=int((time.monotonic() - started) * 1000),
        outcome="success" if result.returncode == 0 else "failure",
    )
    return result


def aws(*args, data=None, check=True):
    result = run(
        ["aws", *args, "--output", "json", "--no-cli-pager"], data=data, check=check
    )
    if not check and result.returncode:
        return result
    return json.loads(result.stdout) if result.stdout.strip() else {}


def private_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as target:
        json.dump(value, target, ensure_ascii=False, indent=2)
    os.chmod(path, 0o600)


def cloud_url(value, name):
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or not parsed.hostname.endswith(".grafana.net")
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.port not in [None, 443]
    ):
        raise CloudError("Endpoint Grafana Cloud inválido: " + name)
    return value.rstrip("/")


def required(name):
    value = os.environ.get(name, "")
    if not value.strip() or "\n" in value or "\r" in value:
        raise CloudError("Configure a variável ou segredo da organização: " + name)
    return value


def authorize_mutation(confirmation):
    if (
        os.environ.get("GITHUB_EVENT_NAME") != "workflow_dispatch"
        or os.environ.get("GITHUB_REF") != "refs/heads/main"
        or confirmation != "APLICAR HML"
    ):
        raise CloudError(
            "A operação exige disparo manual na main e confirmação APLICAR HML."
        )


def config(cluster_count):
    account, region = required("AWS_ACCOUNT_ID"), required("AWS_REGION")
    if (
        not re.fullmatch(r"[0-9]{12}", account)
        or account == "000000000000"
        or not re.fullmatch(r"[a-z]{2}(?:-[a-z]+)+-[0-9]+", region)
    ):
        raise CloudError("Conta ou região AWS inválida.")
    try:
        overrides = json.loads(os.environ.get("FRAMORYX_HML_CONFIG_JSON") or "{}")
        count = int(cluster_count)
    except (ValueError, TypeError):
        raise CloudError(
            "Configuração JSON ou quantidade de clusters inválida."
        ) from None
    if not isinstance(overrides, dict) or count < 1:
        raise CloudError("Informe objeto JSON e pelo menos um cluster.")
    allowed = {
        "name_prefix",
        "vpc_cidr",
        "availability_zones",
        "nat_mode",
        "kubernetes_version",
        "admin_principal_arns",
        "clusters",
        "rds_engine_version",
        "rds_instance_class",
        "rds_multi_az",
        "mq_engine_version",
        "mq_instance_type",
        "mq_deployment_mode",
        "mq_username",
        "ecr_repositories",
        "workload_identities",
    }
    if set(overrides) - allowed:
        raise CloudError("Configuração contém campos não reconhecidos.")
    prefix = overrides.get("name_prefix", "framoryx-hml")
    if not isinstance(prefix, str) or not re.fullmatch(r"[a-z][a-z0-9-]{1,19}", prefix):
        raise CloudError("Prefixo inválido.")
    pools = {
        "system": {
            "instance_types": ["t3.medium"],
            "min_size": 1,
            "max_size": 2,
            "desired_size": 1,
            "disk_size": 30,
        },
        "extraction": {
            "instance_types": ["t3.large"],
            "min_size": 0,
            "max_size": 2,
            "desired_size": 0,
            "disk_size": 50,
            "labels": {"framoryx.io/workload": "extraction"},
            "taints": {
                "extraction": {
                    "key": "framoryx.io/workload",
                    "value": "extraction",
                    "effect": "NO_SCHEDULE",
                }
            },
        },
    }
    clusters = overrides.get(
        "clusters", {f"hml-{i}": {"node_pools": pools} for i in range(1, count + 1)}
    )
    if (
        not isinstance(clusters, dict)
        or len(clusters) != count
        or any(not re.fullmatch(r"[a-z][a-z0-9-]{0,19}", name) for name in clusters)
        or any(
            not isinstance(value, dict) or not isinstance(value.get("node_pools"), dict)
            for value in clusters.values()
        )
    ):
        raise CloudError("O mapa de clusters deve corresponder à quantidade informada.")
    if any(value.get("public_access_cidrs") for value in clusters.values()):
        raise CloudError("A entrega automatizada mantém o endpoint EKS privado.")
    values = {
        "aws_account_id": account,
        "aws_region": region,
        "name_prefix": prefix,
        "clusters": clusters,
        "admin_principal_arns": [
            f"arn:aws:iam::{account}:role/{prefix}-foundation-apply"
        ],
        "rds_instance_class": "db.t4g.micro",
        "rds_multi_az": False,
        "mq_instance_type": "mq.t3.micro",
        "mq_deployment_mode": "SINGLE_INSTANCE",
        "mq_username": "framoryx",
        "ecr_repositories": [],
        "workload_identities": {},
    }
    values.update(overrides)
    values["artifact_bucket_names"] = {
        "originals": f"{prefix}-{account}-{region}-originals",
        "archives": f"{prefix}-{account}-{region}-archives",
    }
    if (
        not isinstance(values["ecr_repositories"], list)
        or not isinstance(values["workload_identities"], dict)
        or not isinstance(values["admin_principal_arns"], list)
        or not values["admin_principal_arns"]
    ):
        raise CloudError(
            "Repositórios, identidades e administradores devem usar os tipos declarados."
        )
    if not all(
        isinstance(arn, str)
        and re.fullmatch(
            r"arn:aws:iam::" + account + r":(?:role|user)/[A-Za-z0-9+=,.@_/-]+", arn
        )
        for arn in values["admin_principal_arns"]
    ):
        raise CloudError(
            "Administradores devem usar ARNs IAM estáveis da conta configurada."
        )
    for identity in values["workload_identities"].values():
        if (
            not isinstance(identity, dict)
            or identity.get("cluster") not in clusters
            or not isinstance(identity.get("namespace"), str)
            or not isinstance(identity.get("service_account"), str)
            or identity.get("namespace")
            in [
                "default",
                "kube-system",
                "kube-public",
                "kube-node-lease",
                "argocd",
                "observability",
            ]
        ):
            raise CloudError("Identidade de workload inválida.")
    for identity in values["workload_identities"].values():
        if "s3_permissions" in identity:
            identity["s3_permissions"] = {
                values["artifact_bucket_names"].get(bucket, bucket): permissions
                for bucket, permissions in identity["s3_permissions"].items()
            }
    for repository in values["ecr_repositories"]:
        if (
            not isinstance(repository, str)
            or not repository.startswith(prefix + "-")
            or not re.fullmatch(r"[a-z0-9]+(?:[._/-][a-z0-9]+)*", repository)
        ):
            raise CloudError("Repositórios ECR devem usar o prefixo da infraestrutura.")
    return values


def foundation_names(values):
    stem = f"{values['name_prefix']}-{values['aws_account_id']}-{values['aws_region']}"
    return {
        "stack": values["name_prefix"] + "-foundation",
        "state_bucket": stem + "-state",
        "artifact_bucket": stem + "-delivery",
    }


def account_check(values):
    identity = aws("sts", "get-caller-identity")
    if identity.get("Account") != values["aws_account_id"]:
        raise CloudError("A identidade AWS não pertence à conta configurada.")


def preflight(values):
    account_check(values)
    zones = values.get("availability_zones")
    available = {
        zone["ZoneName"]
        for zone in aws(
            "ec2",
            "describe-availability-zones",
            "--filters",
            "Name=state,Values=available",
        )["AvailabilityZones"]
    }
    size = 3 if values["mq_deployment_mode"] == "CLUSTER_MULTI_AZ" else 2
    if not zones:
        zones = sorted(available)[:size]
    if (
        not isinstance(zones, list)
        or len(set(zones)) != len(zones)
        or len(zones) < size
        or not set(zones).issubset(available)
    ):
        raise CloudError("Zonas indisponíveis ou insuficientes para o modo escolhido.")
    values["availability_zones"] = zones
    versions = aws(
        "eks", "describe-cluster-versions", "--version-status", "STANDARD_SUPPORT"
    )["clusterVersions"]
    version = values.get("kubernetes_version") or next(
        (item["clusterVersion"] for item in versions if item.get("defaultVersion")),
        None,
    )
    if version not in {item["clusterVersion"] for item in versions}:
        raise CloudError("Versão EKS fora do suporte padrão na região.")
    client = json.loads(
        (Path(__file__).resolve().parents[1] / "kubernetes/charts.json").read_text()
    )["tools"]["kubectl"]["version"]
    if abs(int(client.split(".")[1]) - int(version.split(".")[1])) > 1:
        raise CloudError(
            "Atualize o kubectl fixado antes de provisionar esta versão EKS."
        )
    values["kubernetes_version"] = version
    addons = {}
    for name in ["vpc-cni", "coredns", "kube-proxy", "eks-pod-identity-agent"]:
        response = aws(
            "eks",
            "describe-addon-versions",
            "--kubernetes-version",
            version,
            "--addon-name",
            name,
        )
        candidates = [
            item
            for addon in response.get("addons", [])
            for item in addon.get("addonVersions", [])
            if "amd64" in item.get("architecture", [])
            and any(
                item.get("defaultVersion") and item.get("clusterVersion") == version
                for item in item.get("compatibilities", [])
            )
        ]
        if not candidates:
            raise CloudError("Addon EKS sem versão compatível: " + name)
        addons[name] = candidates[0]["addonVersion"]
    values["eks_addon_versions"] = addons
    rds_version = values.get("rds_engine_version")
    rds_args = ["rds", "describe-db-engine-versions", "--engine", "postgres"] + (
        ["--engine-version", rds_version] if rds_version else ["--default-only"]
    )
    engines = aws(*rds_args)["DBEngineVersions"]
    if not engines:
        raise CloudError("PostgreSQL indisponível na região.")
    values["rds_engine_version"] = engines[0]["EngineVersion"]
    options = aws(
        "rds",
        "describe-orderable-db-instance-options",
        "--engine",
        "postgres",
        "--engine-version",
        values["rds_engine_version"],
        "--db-instance-class",
        values["rds_instance_class"],
    )["OrderableDBInstanceOptions"]
    if not options or (
        values["rds_multi_az"]
        and not any(option.get("MultiAZCapable") for option in options)
    ):
        raise CloudError(
            "Classe PostgreSQL incompatível com a versão ou disponibilidade solicitada."
        )
    options = aws(
        "mq",
        "describe-broker-instance-options",
        "--engine-type",
        "RABBITMQ",
        "--host-instance-type",
        values["mq_instance_type"],
    )["BrokerInstanceOptions"]
    compatible = [
        option
        for option in options
        if values["mq_deployment_mode"] in option.get("SupportedDeploymentModes", [])
        and values["mq_instance_type"] == option.get("HostInstanceType")
    ]
    versions = {
        version
        for option in compatible
        for version in option.get("SupportedEngineVersions", [])
    }
    selected = values.get("mq_engine_version") or (
        max(versions, key=lambda value: tuple(int(part) for part in value.split(".")))
        if versions
        else None
    )
    if selected not in versions:
        raise CloudError("Classe, modo ou versão RabbitMQ incompatível na região.")
    values["mq_engine_version"] = selected
    event(
        "platform.preflight.succeeded",
        message="Conta, zonas, versões e classes conferidas na AWS.",
        clusters=list(values["clusters"]),
        kubernetes=version,
        postgres=values["rds_engine_version"],
        rabbitmq=selected,
    )
    return values
