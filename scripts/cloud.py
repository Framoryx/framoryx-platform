#!/usr/bin/env python3
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import sys
import tarfile
import tempfile
import time

from platform_cloud import (
    CloudError,
    account_check,
    authorize_mutation,
    aws,
    cloud_url,
    config,
    event,
    foundation_names,
    preflight,
    private_json,
    required,
    run,
)

REPOSITORY = Path(__file__).resolve().parents[1]


def outputs(values):
    stack = aws(
        "cloudformation",
        "describe-stacks",
        "--stack-name",
        foundation_names(values)["stack"],
    )["Stacks"][0]
    if stack["StackStatus"] not in ["CREATE_COMPLETE", "UPDATE_COMPLETE"]:
        raise CloudError(
            "A foundation não está pronta; execute primeiro seu workflow de bootstrap."
        )
    return {item["OutputKey"]: item["OutputValue"] for item in stack["Outputs"]}


def write_output(name, value):
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as target:
            target.write(name + "=" + str(value) + "\n")


def validate_cloud_inputs():
    for name in ["GRAFANA_CLOUD_OTLP_URL", "GRAFANA_CLOUD_STACK_URL"]:
        cloud_url(required(name), name)
    if not re.fullmatch(r"[0-9]+", required("GRAFANA_CLOUD_OTLP_INSTANCE_ID")):
        raise CloudError("O identificador OTLP do Grafana Cloud deve ser numérico.")


def seed(values, confirmation):
    authorize_mutation(confirmation)
    account_check(values)
    names = foundation_names(values)
    repository = required("GITHUB_REPOSITORY").split("/")
    if len(repository) != 2:
        raise CloudError("Repositório GitHub inválido.")
    parameters = {
        "ProjectPrefix": values["name_prefix"],
        "StateBucketName": names["state_bucket"],
        "ArtifactBucketName": names["artifact_bucket"],
        "GitHubOwner": repository[0],
        "GitHubRepository": repository[1],
        "GitHubOwnerId": required("GITHUB_REPOSITORY_OWNER_ID"),
        "GitHubRepositoryId": required("GITHUB_REPOSITORY_ID"),
    }
    existing_stack = aws(
        "cloudformation",
        "list-stacks",
        "--stack-status-filter",
        "CREATE_COMPLETE",
        "UPDATE_COMPLETE",
        "UPDATE_ROLLBACK_COMPLETE",
    )
    exists = any(
        stack["StackName"] == names["stack"]
        for stack in existing_stack.get("StackSummaries", [])
    )
    if exists:
        stack = aws(
            "cloudformation", "describe-stacks", "--stack-name", names["stack"]
        )["Stacks"][0]
        parameters["ExistingOidcProviderArn"] = next(
            item["ParameterValue"]
            for item in stack["Parameters"]
            if item["ParameterKey"] == "ExistingOidcProviderArn"
        )
    else:
        provider_suffix = ":oidc-provider/token.actions.githubusercontent.com"
        providers = [
            item["Arn"]
            for item in aws("iam", "list-open-id-connect-providers").get(
                "OpenIDConnectProviderList", []
            )
            if item["Arn"].endswith(provider_suffix)
        ]
        parameters["ExistingOidcProviderArn"] = providers[0] if providers else ""
        if providers:
            provider = aws(
                "iam",
                "get-open-id-connect-provider",
                "--open-id-connect-provider-arn",
                providers[0],
            )
            if "sts.amazonaws.com" not in provider.get("ClientIDList", []):
                aws(
                    "iam",
                    "add-client-id-to-open-id-connect-provider",
                    "--open-id-connect-provider-arn",
                    providers[0],
                    "--client-id",
                    "sts.amazonaws.com",
                )
    run(
        [
            "aws",
            "cloudformation",
            "deploy",
            "--stack-name",
            names["stack"],
            "--template-file",
            str(REPOSITORY / "foundation/hml.json"),
            "--capabilities",
            "CAPABILITY_NAMED_IAM",
            "--no-fail-on-empty-changeset",
            "--parameter-overrides",
            *[key + "=" + value for key, value in parameters.items()],
        ],
        timeout=1800,
    )
    result = outputs(values)
    event(
        "platform.foundation.ready",
        message="Foundation persistida: backend, artefatos e roles OIDC prontos.",
        stack=names["stack"],
    )
    for key in ["PlanRoleArn", "ApplyRoleArn"]:
        event("platform.foundation.role", role=key, arn=result[key])


def upload(path, bucket, key, kms):
    result = aws(
        "s3api",
        "put-object",
        "--bucket",
        bucket,
        "--key",
        key,
        "--body",
        str(path),
        "--server-side-encryption",
        "aws:kms",
        "--ssekms-key-id",
        kms,
    )
    version = result.get("VersionId")
    if not version or version == "null":
        raise CloudError("O bucket de entrega precisa manter versões dos artefatos.")
    return version


def download(bucket, key, version, target, expected):
    if not re.fullmatch(r"[a-f0-9]{64}", expected) or not version or version == "null":
        raise CloudError("Referência de artefato inválida.")
    aws(
        "s3api",
        "get-object",
        "--bucket",
        bucket,
        "--key",
        key,
        "--version-id",
        version,
        str(target),
    )
    if hashlib.sha256(Path(target).read_bytes()).hexdigest() != expected:
        raise CloudError("Checksum do artefato não confere.")
    os.chmod(target, 0o600)


def terraform_init(foundation):
    directory = REPOSITORY / "terraform/environments/hml"
    run(
        [
            "terraform",
            "-chdir=" + str(directory),
            "init",
            "-input=false",
            "-reconfigure",
            "-lockfile=readonly",
            "-backend-config=bucket=" + foundation["StateBucket"],
            "-backend-config=key=hml/terraform.tfstate",
            "-backend-config=region=" + required("AWS_REGION"),
            "-backend-config=encrypt=true",
            "-backend-config=use_lockfile=true",
            "-backend-config=kms_key_id=" + foundation["StateKeyArn"],
        ],
        timeout=600,
    )
    return directory


def validate_plan(document, allow_deletions=False):
    changes = document.get("resource_changes", [])
    if (
        any("delete" in item["change"]["actions"] for item in changes)
        and not allow_deletions
    ):
        raise CloudError(
            "O plano contém exclusões ou substituições. Revise-o e habilite a opção explícita de exclusões antes de continuar."
        )
    return {
        action: sum(action in item["change"]["actions"] for item in changes)
        for action in ["create", "update", "delete"]
    }


def plan(values, allow_deletions):
    validate_cloud_inputs()
    required("MQ_PASSWORD")
    os.environ["TF_VAR_mq_password"] = os.environ["MQ_PASSWORD"]
    values = preflight(values)
    foundation = outputs(values)
    values["delivery_artifact_bucket"] = foundation["ArtifactBucket"]
    values["delivery_artifact_key_arn"] = foundation["ArtifactKeyArn"]
    directory = terraform_init(foundation)
    with tempfile.TemporaryDirectory(prefix="framoryx-plan-") as temporary:
        temporary = Path(temporary)
        variables = temporary / "variables.json"
        private_json(variables, values)
        target = temporary / "hml.tfplan"
        run(
            [
                "terraform",
                "-chdir=" + str(directory),
                "plan",
                "-input=false",
                "-lock-timeout=5m",
                "-var-file=" + str(variables),
                "-out=" + str(target),
            ],
            timeout=1800,
        )
        document = json.loads(
            run(
                ["terraform", "-chdir=" + str(directory), "show", "-json", str(target)]
            ).stdout
        )
        counts = validate_plan(document, allow_deletions)
        commit = required("GITHUB_SHA")
        key = (
            "plans/"
            + required("GITHUB_RUN_ID")
            + "-"
            + os.environ.get("GITHUB_RUN_ATTEMPT", "1")
        )
        version = upload(
            target,
            foundation["ArtifactBucket"],
            key + "/hml.tfplan",
            foundation["ArtifactKeyArn"],
        )
        manifest = {
            "commit": commit,
            "account": values["aws_account_id"],
            "region": values["aws_region"],
            "foundation": foundation,
            "config": values,
            "plan": {
                "key": key + "/hml.tfplan",
                "version": version,
                "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
            },
            "counts": counts,
        }
        path = temporary / "manifest.json"
        private_json(path, manifest)
        manifest_version = upload(
            path,
            foundation["ArtifactBucket"],
            key + "/manifest.json",
            foundation["ArtifactKeyArn"],
        )
        write_output("manifest_key", key + "/manifest.json")
        write_output("manifest_version", manifest_version)
        write_output("manifest_sha256", hashlib.sha256(path.read_bytes()).hexdigest())
        event(
            "platform.plan.ready",
            message="Plano protegido no S3, sem artefatos sensíveis no GitHub.",
            **counts,
        )
        if os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
                summary.write(
                    "## Plano HML\n\nCommit: `"
                    + commit
                    + "`\n\n"
                    + "\n".join(f"- {key}: {value}" for key, value in counts.items())
                    + "\n\nOs valores do plano permanecem no S3 criptografado.\n"
                )


def manifest_download(values, args, temporary):
    foundation = outputs(values)
    target = Path(temporary) / "manifest.json"
    if not args.manifest_key.startswith("plans/") or ".." in args.manifest_key.split(
        "/"
    ):
        raise CloudError("Chave de plano inválida.")
    download(
        foundation["ArtifactBucket"],
        args.manifest_key,
        args.manifest_version,
        target,
        args.manifest_sha256,
    )
    manifest = json.loads(target.read_text())
    if (
        manifest["commit"] != required("GITHUB_SHA")
        or manifest["account"] != values["aws_account_id"]
        or manifest["region"] != values["aws_region"]
        or manifest["foundation"] != foundation
    ):
        raise CloudError("O plano não pertence à revisão, conta ou foundation atual.")
    return manifest


def apply(values, args):
    authorize_mutation(args.confirmation)
    account_check(values)
    with tempfile.TemporaryDirectory(prefix="framoryx-apply-") as temporary:
        manifest = manifest_download(values, args, temporary)
        target = Path(temporary) / "hml.tfplan"
        reference = manifest["plan"]
        download(
            manifest["foundation"]["ArtifactBucket"],
            reference["key"],
            reference["version"],
            target,
            reference["sha256"],
        )
        directory = terraform_init(manifest["foundation"])
        run(
            [
                "terraform",
                "-chdir=" + str(directory),
                "apply",
                "-input=false",
                "-lock-timeout=5m",
                str(target),
            ],
            timeout=7200,
        )
        raw = json.loads(
            run(["terraform", "-chdir=" + str(directory), "output", "-json"]).stdout
        )
        inventory = {
            "config": manifest["config"],
            "outputs": {key: value["value"] for key, value in raw.items()},
            "grafana": {
                "otlp_url": cloud_url(required("GRAFANA_CLOUD_OTLP_URL"), "OTLP"),
                "instance_id": required("GRAFANA_CLOUD_OTLP_INSTANCE_ID"),
                "stack_url": cloud_url(required("GRAFANA_CLOUD_STACK_URL"), "stack"),
                "datasource_uids": {
                    signal: os.environ[
                        "GRAFANA_CLOUD_" + signal.upper() + "_DATASOURCE_UID"
                    ]
                    for signal in ["metrics", "logs", "traces"]
                    if os.environ.get(
                        "GRAFANA_CLOUD_" + signal.upper() + "_DATASOURCE_UID"
                    )
                },
            },
            "repository": required("GITHUB_REPOSITORY"),
            "commit": required("GITHUB_SHA"),
        }
        path = Path(temporary) / "inventory.json"
        private_json(path, inventory)
        key = args.manifest_key.rsplit("/", 1)[0] + "/inventory.json"
        version = upload(
            path,
            manifest["foundation"]["ArtifactBucket"],
            key,
            manifest["foundation"]["ArtifactKeyArn"],
        )
        write_output("inventory_key", key)
        write_output("inventory_version", version)
        write_output("inventory_sha256", hashlib.sha256(path.read_bytes()).hexdigest())
        event(
            "platform.apply.completed",
            message="Infraestrutura aplicada; inventário protegido disponível para bootstrap.",
        )


def inventory_download(values, args, temporary):
    foundation = outputs(values)
    path = Path(temporary) / "inventory.json"
    if not args.inventory_key.startswith("plans/") or ".." in args.inventory_key.split(
        "/"
    ):
        raise CloudError("Chave de inventário inválida.")
    download(
        foundation["ArtifactBucket"],
        args.inventory_key,
        args.inventory_version,
        path,
        args.inventory_sha256,
    )
    inventory = json.loads(path.read_text())
    if (
        inventory["commit"] != required("GITHUB_SHA")
        or inventory["config"]["aws_account_id"] != values["aws_account_id"]
        or inventory["config"]["aws_region"] != values["aws_region"]
        or inventory["repository"] != required("GITHUB_REPOSITORY")
    ):
        raise CloudError("Inventário de outra revisão ou conta.")
    return foundation, inventory


def secrets(values, args):
    authorize_mutation(args.confirmation)
    with tempfile.TemporaryDirectory(prefix="framoryx-secrets-") as temporary:
        _, inventory = inventory_download(values, args, temporary)
        references = inventory["outputs"]["bootstrap"]
        for key, variable in [
            ("grafana_secret_arn", "GRAFANA_CLOUD_TOKEN"),
            ("grafana_api_secret_arn", "GRAFANA_CLOUD_API_TOKEN"),
            ("github_secret_arn", "GITHUB_DISCOVERY_TOKEN"),
        ]:
            path = Path(temporary) / "secret.json"
            private_json(path, {"token": required(variable)})
            aws(
                "secretsmanager",
                "put-secret-value",
                "--secret-id",
                references[key],
                "--secret-string",
                "file://" + str(path),
            )
            path.unlink()
        event(
            "platform.secrets.updated",
            message="Credenciais entregues ao Secrets Manager sem incluí-las no estado Terraform.",
        )


def cluster_inventory(inventory, alias):
    if (
        alias not in inventory["config"]["clusters"]
        or alias not in inventory["outputs"]["clusters"]
    ):
        raise CloudError("Alias de cluster não consta do inventário aplicado.")
    result = copy.deepcopy(inventory)
    result["config"]["clusters"] = {alias: result["config"]["clusters"][alias]}
    result["outputs"]["clusters"] = {alias: result["outputs"]["clusters"][alias]}
    result["config"]["workload_identities"] = {
        key: value
        for key, value in result["config"].get("workload_identities", {}).items()
        if value["cluster"] == alias
    }
    return result


def bootstrap(values, args):
    authorize_mutation(args.confirmation)
    build_id = None
    previous = {
        sig: signal.signal(
            sig, lambda number, frame: (_ for _ in ()).throw(KeyboardInterrupt())
        )
        for sig in [signal.SIGTERM, signal.SIGINT]
    }
    try:
        with tempfile.TemporaryDirectory(prefix="framoryx-bootstrap-") as temporary:
            temporary = Path(temporary)
            foundation, inventory = inventory_download(values, args, temporary)
            if args.cluster_alias:
                inventory = cluster_inventory(inventory, args.cluster_alias)
            path = temporary / "inventory.json"
            private_json(path, inventory)
            bundle = temporary / "platform.tar.gz"
            with tarfile.open(bundle, "w:gz") as archive:
                for name in ["scripts", "observability", "kubernetes", "gitops"]:
                    for source in sorted((REPOSITORY / name).rglob("*")):
                        if (
                            source.is_file()
                            and "__pycache__" not in source.parts
                            and not source.is_symlink()
                        ):
                            archive.add(
                                source,
                                arcname=str(source.relative_to(REPOSITORY)),
                                recursive=False,
                            )
                archive.add(path, arcname="inventory.json")
            key = (
                "bootstrap/"
                + required("GITHUB_SHA")
                + "/"
                + required("GITHUB_RUN_ID")
                + "-"
                + os.environ.get("GITHUB_RUN_ATTEMPT", "1")
                + ".tar.gz"
            )
            version = upload(
                bundle, foundation["ArtifactBucket"], key, foundation["ArtifactKeyArn"]
            )
            overrides = [
                {"name": name, "value": value, "type": "PLAINTEXT"}
                for name, value in [
                    ("BUNDLE_KEY", key),
                    ("BUNDLE_VERSION", version),
                    ("BUNDLE_SHA256", hashlib.sha256(bundle.read_bytes()).hexdigest()),
                ]
            ]
            build = aws(
                "codebuild",
                "start-build",
                "--project-name",
                inventory["outputs"]["bootstrap"]["project_name"],
                "--environment-variables-override",
                json.dumps(overrides),
            )["build"]
            build_id = build["id"]
            event(
                "platform.bootstrap.started",
                message="Bootstrap temporário iniciado dentro da VPC.",
                buildId=build_id,
            )
            deadline = time.monotonic() + 2100
            while time.monotonic() < deadline:
                build = aws("codebuild", "batch-get-builds", "--ids", build_id)[
                    "builds"
                ][0]
                if build["buildStatus"] == "SUCCEEDED":
                    build_id = None
                    event(
                        "platform.bootstrap.completed",
                        message="Kubernetes, GitOps e ingestão no Grafana Cloud verificados pelo executor.",
                    )
                    return
                if build["buildStatus"] not in ["IN_PROGRESS"]:
                    build_id = None
                    raise CloudError(
                        "Bootstrap reprovado no CodeBuild: " + build["buildStatus"]
                    )
                time.sleep(15)
            raise CloudError("Prazo do bootstrap Kubernetes excedido.")
    finally:
        for sig in previous:
            signal.signal(sig, signal.SIG_IGN)
        try:
            if build_id:
                aws(
                    "codebuild",
                    "stop-build",
                    "--id",
                    build_id,
                    "--cli-connect-timeout",
                    "5",
                    "--cli-read-timeout",
                    "15",
                )
        finally:
            for sig, handler in previous.items():
                signal.signal(sig, handler)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "operation", choices=["check", "seed", "plan", "apply", "secrets", "bootstrap"]
    )
    parser.add_argument("--cluster-count", default="1")
    parser.add_argument("--confirmation", default="")
    parser.add_argument("--cluster-alias", default="")
    parser.add_argument("--allow-deletions", action="store_true")
    for name in [
        "manifest-key",
        "manifest-version",
        "manifest-sha256",
        "inventory-key",
        "inventory-version",
        "inventory-sha256",
    ]:
        parser.add_argument("--" + name)
    args = parser.parse_args(argv)
    try:
        values = config(args.cluster_count)
        if args.operation == "check":
            if os.environ.get("HML_OPERATION") == "apply":
                authorize_mutation(
                    args.confirmation or os.environ.get("HML_CONFIRMATION", "")
                )
            validate_cloud_inputs()
            write_output("cluster_aliases", json.dumps(list(values["clusters"])))
            for kind in ["plan", "apply"]:
                write_output(
                    kind + "_role_arn",
                    f"arn:aws:iam::{values['aws_account_id']}:role/{values['name_prefix']}-foundation-{kind}",
                )
            event(
                "platform.config.valid",
                message="Configuração não secreta validada.",
                clusters=list(values["clusters"]),
            )
        elif args.operation == "seed":
            seed(values, args.confirmation)
        elif args.operation == "plan":
            plan(values, args.allow_deletions)
        elif args.operation == "apply":
            apply(values, args)
        elif args.operation == "secrets":
            secrets(values, args)
        else:
            bootstrap(values, args)
    except (CloudError, ValueError, KeyError, TypeError, KeyboardInterrupt) as error:
        event(
            "platform.operation.failed",
            message=str(error)
            if isinstance(error, CloudError)
            else "Operação interrompida ou resposta inválida.",
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
