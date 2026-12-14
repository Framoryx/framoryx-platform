#!/usr/bin/env bash
set -euo pipefail

destination="${1:-${RUNNER_TEMP:-/tmp}/framoryx-tools}"
if [[ "$(uname -s)" != Linux || "$(uname -m)" != x86_64 ]]; then
  printf 'Este instalador exige Linux x86_64.\n' >&2
  exit 1
fi

version=3.19.0
expected=a7f81ce08007091b86d8bd696eb4d86b8d0f2e1b9f6c714be62f82f96a594496
temporary="$(mktemp -d)"
trap 'rm -rf "$temporary"' EXIT
curl --fail --silent --show-error --location --retry 3 \
  "https://get.helm.sh/helm-v${version}-linux-amd64.tar.gz" --output "$temporary/helm.tar.gz"
printf '%s  %s\n' "$expected" "$temporary/helm.tar.gz" | sha256sum --check --strict -
tar -xzf "$temporary/helm.tar.gz" -C "$temporary" linux-amd64/helm
mkdir -p "$destination"
install -m 0755 "$temporary/linux-amd64/helm" "$destination/helm"
if [[ -n "${GITHUB_PATH:-}" ]]; then
  printf '%s\n' "$destination" >> "$GITHUB_PATH"
fi
"$destination/helm" version --short
