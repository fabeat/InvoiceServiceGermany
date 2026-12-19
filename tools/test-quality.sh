#!/usr/bin/env bash
set -euo pipefail

tools="$PWD/tools"
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
cd -P "$scratch"
unset DIFF_BASE GIT_DIR GIT_INDEX_FILE GIT_WORK_TREE
git init -q -b main
git -c user.name=Test -c user.email=test@example.invalid -c commit.gpgsign=false \
    commit --allow-empty -qm "Empty test tree"

expect_failure() {
    local expected=$1
    shift
    if "$@" > result.log 2>&1 || ! grep -Fq "$expected" result.log; then
        echo "Expected rejection by $*" >&2
        exit 1
    fi
}

mkdir -p src/invoices/domain build
file=src/invoices/domain/example.py
unchanged=src/invoices/domain/unchanged.py
for i in {1..980}; do echo "n = $i"; done > "$unchanged"
git add "$unchanged"
git -c user.name=Test -c user.email=test@example.invalid -c commit.gpgsign=false \
    commit -qm "Add unchanged test lines"
export DIFF_BASE=HEAD
for i in {1..20}; do echo "n = $i"; done > "$file"

report() {
    local total=$1 valid=$2 changed=$3 changed_lines=${4:-20} i
    {
        printf '<coverage lines-covered="%d" lines-valid="%d"><sources><source>%s/src/invoices</source></sources>' \
            "$total" "$valid" "$PWD"
        printf '<packages><package><classes><class filename="domain/example.py"><lines>'
        for ((i=1; i<=changed_lines; i++)); do
            printf '<line number="%d" hits="%d"/>' "$i" "$((i <= changed))"
        done
        printf '</lines></class><class filename="domain/unchanged.py"><lines>'
        for ((i=1; i<=valid-changed_lines; i++)); do
            printf '<line number="%d" hits="%d"/>' "$i" "$((i <= total-changed))"
        done
        echo '</lines></class></classes></package></packages></coverage>'
    } > build/coverage.xml
}

# Invalid reports must never pass, even when there are no measured changes.
expect_failure 'Invalid coverage report' bash "$tools/check-coverage.sh"
for xml in '' '<coverage' '<coverage/>' \
    '<coverage lines-covered="" lines-valid="10"/>' \
    '<coverage lines-covered="-1" lines-valid="10"/>' \
    '<coverage lines-covered="9.5" lines-valid="10"/>' \
    '<coverage lines-covered="a" lines-valid="10"/>' \
    '<coverage lines-covered="0" lines-valid="0"/>' \
    '<coverage lines-covered="11" lines-valid="10"/>' \
    '<other lines-covered="10" lines-valid="10"/>'; do
    printf '%s' "$xml" > build/coverage.xml
    expect_failure 'Invalid coverage report' bash "$tools/check-coverage.sh"
done

# Total and changed-line coverage must each meet the threshold independently.
report 179 200 18
expect_failure 'Total coverage is below 90%' bash "$tools/check-coverage.sh"
git add "$file"
expect_failure 'Total coverage is below 90%' bash "$tools/check-coverage.sh"
report 899 1000 18
expect_failure 'Total coverage is below 90%' bash "$tools/check-coverage.sh"
report 180 200 18
bash "$tools/check-coverage.sh"
for i in {1..200}; do echo "n = $i"; done > "$file"
report 360 400 179 200
expect_failure 'Coverage is below 90%' bash "$tools/check-coverage.sh"
report 360 400 180 200
bash "$tools/check-coverage.sh"
