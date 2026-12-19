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

# Compare counts directly because displayed percentages can round up to the limit.
python - <<'PYTHON'
import re
import sys
import xml.etree.ElementTree as ET

try:
    root = ET.parse("build/coverage.xml").getroot()
    counts = [root.attrib[key] for key in ("lines-covered", "lines-valid")]
    if root.tag != "coverage" or not all(re.fullmatch(r"[0-9]+", count) for count in counts):
        raise ValueError("invalid line counts")
    covered, valid = map(int, counts)
    if valid == 0 or covered > valid:
        raise ValueError("inconsistent line counts")
except (OSError, ET.ParseError, KeyError, ValueError) as error:
    print(f"Invalid coverage report: {error}", file=sys.stderr)
    sys.exit(1)

if covered * 100 < valid * 90:
    print(f"Total coverage is below 90% ({covered}/{valid} lines).", file=sys.stderr)
    sys.exit(1)
print(f"Total coverage: {covered}/{valid} lines.")
PYTHON

diff-cover build/coverage.xml --fail-under 90 --compare-branch "$base" \
    --diff-range-notation=.. --include-untracked --include 'src/invoices/**/*.py'
