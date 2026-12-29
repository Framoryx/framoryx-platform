#!/usr/bin/env python3
import argparse
import gzip
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile

REPOSITORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY / "scripts"))

from platform_runtime import CloudError, event

ENTRYPOINT = "scripts/bootstrap-kubernetes.py"
INVENTORY_NAME = "inventory.json"
BUNDLE_FILES = (
    "scripts/bootstrap-kubernetes.py",
    "scripts/platform_runtime.py",
    "scripts/grafana-cloud.py",
    "kubernetes/inventory.schema.json",
    "kubernetes/charts.json",
    "kubernetes/argocd/values.yaml",
    "observability/charts.json",
    "observability/values.yaml",
    "observability/dashboards/framoryx-hml.json",
)
MAX_FILE_BYTES = 8 * 1024 * 1024


def load_bootstrap():
    spec = importlib.util.spec_from_file_location(
        "framoryx_bootstrap_kubernetes", REPOSITORY / ENTRYPOINT
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def source_file(relative):
    path = REPOSITORY / relative
    if path.is_symlink() or not path.is_file():
        raise CloudError("Arquivo do bundle ausente ou não regular: " + relative)
    if REPOSITORY not in path.resolve().parents:
        raise CloudError("Arquivo do bundle fora do repositório: " + relative)
    data = path.read_bytes()
    if len(data) > MAX_FILE_BYTES:
        raise CloudError("Arquivo do bundle excede o limite: " + relative)
    return data


def checkout_state():
    try:
        head = subprocess.run(
            ["git", "-C", str(REPOSITORY), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        ).stdout.strip()
        changes = subprocess.run(
            [
                "git",
                "-C",
                str(REPOSITORY),
                "status",
                "--porcelain",
                "--untracked-files=all",
                "--",
                *BUNDLE_FILES,
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        raise CloudError("Não foi possível conferir a revisão da plataforma.") from None
    return head, changes


def verify_checkout(commit, state=checkout_state):
    head, changes = state()
    if head != commit:
        raise CloudError(
            "A revisão da plataforma no inventário difere da revisão empacotada."
        )
    if changes:
        raise CloudError("Arquivos do bundle possuem alterações não versionadas.")


def member(name, size, mode):
    info = tarfile.TarInfo(name)
    info.size = size
    info.mode = mode
    info.mtime = 0
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    info.type = tarfile.REGTYPE
    return info


def build_archive(inventory_bytes):
    payload = io.BytesIO()
    with gzip.GzipFile(fileobj=payload, mode="wb", mtime=0) as compressed:
        with tarfile.open(
            fileobj=compressed, mode="w", format=tarfile.PAX_FORMAT
        ) as archive:
            for relative in sorted(BUNDLE_FILES):
                data = source_file(relative)
                archive.addfile(member(relative, len(data), 0o644), io.BytesIO(data))
            archive.addfile(
                member(INVENTORY_NAME, len(inventory_bytes), 0o600),
                io.BytesIO(inventory_bytes),
            )
    return payload.getvalue()


def write_private(path, data):
    path = Path(path)
    if REPOSITORY == path.resolve().parent or REPOSITORY in path.resolve().parents:
        raise CloudError("O bundle não pode ser gravado dentro do repositório.")
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "wb") as target:
        target.write(data)
    os.chmod(path, 0o600)


def package(inventory_path, output, state=checkout_state):
    bootstrap = load_bootstrap()
    document = bootstrap.load_json(inventory_path, "inventário")
    normalized = bootstrap.validate_inventory(document)
    verify_checkout(normalized["commit"], state)
    inventory_bytes = (
        json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode()
    data = build_archive(inventory_bytes)
    write_private(output, data)
    return {
        "archive": str(Path(output)),
        "sha256": hashlib.sha256(data).hexdigest(),
        "size": len(data),
        "entrypoint": ENTRYPOINT,
        "inventory": INVENTORY_NAME,
        "files": len(BUNDLE_FILES) + 1,
        "platformCommit": normalized["commit"],
        "infrastructureCommit": normalized["infrastructure"]["commit"],
        "clusters": [item["key"] for item in normalized["clusters"]],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Empacota o bootstrap Kubernetes da plataforma para execução privada."
    )
    parser.add_argument("--inventory", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args(argv)
    try:
        result = package(args.inventory, args.output)
    except CloudError as error:
        event("platform.bundle.failed", message=str(error))
        return 1
    print(json.dumps(result, ensure_ascii=False, sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
