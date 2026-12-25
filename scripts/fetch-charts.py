#!/usr/bin/env python3
import argparse
import hashlib
import json
from pathlib import Path
import time
from urllib.parse import urlsplit
import urllib.request


def fetch(manifest, directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    result = {}
    document = json.loads(Path(manifest).read_text())
    for name, entry in document.get("artifacts", document).items():
        if not isinstance(entry, dict) or "url" not in entry or "sha256" not in entry:
            continue
        url, expected = entry["url"], entry["sha256"]
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or parsed.hostname not in ["github.com", "get.helm.sh", "dl.k8s.io"]
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("Origem de componente não autorizada.")
        path = directory / Path(parsed.path).name
        if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == expected:
            result[name] = str(path)
            continue
        for attempt in range(3):
            try:
                with urllib.request.urlopen(url, timeout=60) as response:
                    data = response.read(100 * 1024 * 1024 + 1)
                if (
                    len(data) > 100 * 1024 * 1024
                    or hashlib.sha256(data).hexdigest() != expected
                ):
                    raise ValueError("Checksum do componente não confere: " + name)
                path.write_bytes(data)
                result[name] = str(path)
                break
            except OSError:
                if attempt == 2:
                    raise
                time.sleep(attempt + 1)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--directory", required=True)
    args = parser.parse_args()
    print(json.dumps(fetch(args.manifest, args.directory)))
