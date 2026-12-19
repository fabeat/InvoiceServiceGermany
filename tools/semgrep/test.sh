#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "$0")" && pwd)"
temporary="$(mktemp -d "${TMPDIR:-/tmp}/invoice-semgrep.XXXXXX")"
trap 'rm -rf "$temporary"' EXIT

# Keep intentionally invalid examples out of Python linting and type checking.
mkdir -p "$temporary/src/invoices/domain"
cp "$root/rules.yaml" "$temporary/rules.yaml"
cp "$root/rules.py.txt" "$temporary/src/invoices/domain/rules.py"

uvx --python 3.12 --from semgrep==1.189.0 semgrep scan --test \
    --config "$temporary/rules.yaml" --metrics=off --disable-version-check --strict \
    "$temporary/src/invoices/domain/rules.py"
