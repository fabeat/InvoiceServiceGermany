#!/usr/bin/env bash
set -euo pipefail

# Prefer the event's exact base. A first push has an all-zero "before" SHA.
base=${DIFF_BASE:-}
if [[ "$base" =~ ^0{40}$ ]]; then
    base=$(git hash-object -t tree /dev/null)
elif [[ -z "$base" ]]; then
    for ref in origin/main main; do
        if git rev-parse --verify --quiet "$ref^{commit}" >/dev/null; then
            base=$(git merge-base "$ref" HEAD)
            break
        fi
    done
    if [[ -z "$base" || "$base" == "$(git rev-parse HEAD)" ]]; then
        base=$(git rev-parse --verify --quiet HEAD^ || git hash-object -t tree /dev/null)
    fi
else
    base=$(git rev-parse --verify --end-of-options "$base^{commit}")
fi

diff-cover build/coverage.xml --fail-under 90 --compare-branch "$base" \
    --diff-range-notation=.. --include-untracked --include 'src/invoices/**/*.py'
