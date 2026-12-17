#!/usr/bin/env bash
set -euo pipefail

destination="${1:-${RUNNER_TEMP:-/tmp}/framoryx-tools}"
if [[ "$(uname -s)" != Linux || "$(uname -m)" != x86_64 ]]; then
  printf 'Este instalador exige Linux x86_64.\n' >&2
  exit 1
fi

version=1.15.5
expected=702b2136af6728c8ff037f843dd2dbce2b7ad88786b7381d1d72aefa250f601c
temporary="$(mktemp -d)"
trap 'rm -rf "$temporary"' EXIT
curl --fail --silent --show-error --location --retry 3 \
  "https://releases.hashicorp.com/terraform/${version}/terraform_${version}_linux_amd64.zip" --output "$temporary/terraform.zip"
printf '%s  %s\n' "$expected" "$temporary/terraform.zip" | sha256sum --check --strict -
unzip -q "$temporary/terraform.zip" terraform -d "$temporary"
mkdir -p "$destination"
install -m 0755 "$temporary/terraform" "$destination/terraform"
if [[ -n "${GITHUB_PATH:-}" ]]; then
  printf '%s\n' "$destination" >> "$GITHUB_PATH"
fi
"$destination/terraform" version
