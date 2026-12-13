import argparse
from pathlib import Path
import subprocess

import yaml


def validate(chart, config):
    values = yaml.safe_load(config.read_text())
    name = values["application"]["name"]
    namespace = values["deployment"]["namespace"]
    command = ["helm", "lint", str(chart), "--strict", "--namespace", namespace, "-f", str(config)]
    subprocess.run(command, check=True)
    subprocess.run(
        ["helm", "template", name, str(chart), "--namespace", namespace, "-f", str(config),
         "--set", "deployment.enabled=true"],
        check=True, stdout=subprocess.DEVNULL,
    )
    print("Configuração e manifests ativos validados, sem implantação.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("config", type=Path)
    parser.add_argument("--chart", type=Path, default=Path("charts/workload"))
    args = parser.parse_args()
    validate(args.chart, args.config)
