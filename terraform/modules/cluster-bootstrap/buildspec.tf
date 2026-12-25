locals {
  bundle_command = <<-PYTHON
            python3 - <<'PY'
            import hashlib
            import os
            from pathlib import Path, PurePosixPath
            import re
            import subprocess
            import tarfile

            key = os.environ.get("BUNDLE_KEY", "")
            version = os.environ.get("BUNDLE_VERSION", "")
            expected = os.environ.get("BUNDLE_SHA256", "")
            if not re.fullmatch(r"bootstrap/[A-Za-z0-9._/-]+[.]tar[.]gz", key) or any(part in (".", "..") for part in key.split("/")):
                raise SystemExit("Chave do bundle de bootstrap inválida")
            if not version or version == "null" or not re.fullmatch(r"[a-f0-9]{64}", expected):
                raise SystemExit("Versão imutável e checksum do bundle são obrigatórios")
            archive = Path("/tmp/platform-bundle.tar.gz")
            subprocess.run(["aws", "s3api", "get-object", "--bucket", os.environ["ARTIFACT_BUCKET"], "--key", key, "--version-id", version, str(archive)], check=True, stdout=subprocess.DEVNULL)
            with archive.open("rb") as payload:
                if hashlib.file_digest(payload, "sha256").hexdigest() != expected:
                    raise SystemExit("Checksum do bundle de bootstrap divergente")
            destination = Path("/tmp/platform")
            destination.mkdir(mode=0o700)
            with tarfile.open(archive, "r:gz") as source:
                members = source.getmembers()
                if len(members) > 10000 or sum(member.size for member in members) > 536870912:
                    raise SystemExit("Bundle de bootstrap excede o orçamento")
                names = set()
                for member in members:
                    path = PurePosixPath(member.name)
                    if path.is_absolute() or ".." in path.parts or member.name in names or not (member.isfile() or member.isdir()):
                        raise SystemExit("Bundle de bootstrap contém caminho ou tipo inválido")
                    names.add(member.name)
                    target = destination.joinpath(*path.parts)
                    if member.isdir():
                        target.mkdir(parents=True, exist_ok=True, mode=0o700)
                    else:
                        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                        with source.extractfile(member) as reader, target.open("xb") as writer:
                            while chunk := reader.read(1048576):
                                writer.write(chunk)
                        target.chmod(0o600)
            archive.unlink()
            PY
  PYTHON

  buildspec = yamlencode({
    version = "0.2"
    env     = { shell = "bash" }
    phases = {
      build = {
        commands = [
          "set -euo pipefail",
          local.bundle_command,
          "cd /tmp/platform && python3 scripts/bootstrap-kubernetes.py --inventory /tmp/platform/inventory.json"
        ]
      }
    }
  })
}
