import base64
import json
import os
from pathlib import Path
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
            env=dict(os.environ, AWS_PAGER=""),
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


def account_check(values):
    identity = aws("sts", "get-caller-identity")
    if identity.get("Account") != values["aws_account_id"]:
        raise CloudError("A identidade AWS não pertence à conta configurada.")
