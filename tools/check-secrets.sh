#!/usr/bin/env bash
set -euo pipefail

snapshot=$(mktemp -d)
trap 'rm -rf -- "$snapshot"' EXIT
options=(--no-banner --redact=100 --ignore-gitleaks-allow)

# Check the index independently so an unstaged edit cannot conceal a staged leak.
gitleaks git --pre-commit --staged "${options[@]}" .
git ls-files -z --cached --others --exclude-standard | while IFS= read -r -d '' file; do
    if [[ -f "$file" && ! -L "$file" ]]; then
        printf '%s\0' "$file"
    fi
done | tar -cf - --null -T - | tar -xf - -C "$snapshot"
gitleaks dir "${options[@]}" "$snapshot"
