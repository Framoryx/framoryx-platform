#!/usr/bin/env python3
import json
import os
from pathlib import Path
import re
import subprocess

REPOSITORY = "Framoryx/framoryx-platform"
RELEASES = Path(__file__).resolve().parents[1] / "kubernetes/workload-releases.json"
REMOTES = {
    "https://github.com/" + REPOSITORY,
    "https://github.com/" + REPOSITORY + ".git",
    "git@github.com:" + REPOSITORY + ".git",
}


def git(*args, check=True):
    return subprocess.run(["git", *args], check=check, capture_output=True, text=True)


def main():
    if (
        os.environ.get("GITHUB_REF") != "refs/heads/main"
        or os.environ.get("GITHUB_EVENT_NAME") != "workflow_dispatch"
    ):
        raise SystemExit("Publicação de chart exige workflow manual na main.")
    if os.environ.get("GITHUB_REPOSITORY") != REPOSITORY:
        raise SystemExit("Publicação de chart permitida somente em " + REPOSITORY + ".")
    if git("remote", "get-url", "origin", check=False).stdout.strip() not in REMOTES:
        raise SystemExit("O remoto origin não corresponde a " + REPOSITORY + ".")
    versions = json.loads(RELEASES.read_text())
    git("fetch", "origin", "main", "--tags")
    for version, commit in versions.items():
        if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version) or not re.fullmatch(
            r"[a-f0-9]{40}", commit
        ):
            raise SystemExit("Referência de chart inválida.")
        if git(
            "merge-base", "--is-ancestor", commit, "origin/main", check=False
        ).returncode:
            raise SystemExit(
                "A revisão do chart precisa pertencer ao histórico aprovado da main."
            )
        chart = git("show", commit + ":charts/workload/Chart.yaml").stdout
        if (
            re.search(
                r"^version:\s*[\"\']?" + re.escape(version) + r"[\"\']?\s*$",
                chart,
                re.M,
            )
            is None
        ):
            raise SystemExit("A versão declarada difere do chart na revisão fixada.")
        tag = "workload-" + version
        existing = git("rev-parse", "--verify", tag + "^{commit}", check=False)
        if existing.returncode == 0:
            if existing.stdout.strip() != commit:
                raise SystemExit(
                    "Tag existente aponta para outra revisão; não será sobrescrita."
                )
        else:
            git("tag", tag, commit)
            git("push", "origin", "refs/tags/" + tag)
        print("Chart disponível: " + tag)


if __name__ == "__main__":
    main()
