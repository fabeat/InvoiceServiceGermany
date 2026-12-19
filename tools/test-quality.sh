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
for i in {1..10}; do echo "n = $i"; done > "$file"
report() {
    {
        printf '<coverage><sources><source>%s/src/invoices</source></sources>' "$PWD"
        printf '<packages><package><classes><class filename="domain/example.py"><lines>'
        for i in {1..10}; do
            printf '<line number="%d" hits="%d"/>' "$i" "$((i <= $1))"
        done
        echo '</lines></class></classes></package></packages></coverage>'
    } > build/coverage.xml
}
report 8
expect_failure 'Coverage is below 90%' bash "$tools/check-coverage.sh"
git add "$file"
expect_failure 'Coverage is below 90%' bash "$tools/check-coverage.sh"
report 9
bash "$tools/check-coverage.sh"

# Reproduce a scanner finding with synthetic data without committing it.
printf '%s="%s"\n' secret VERTRAULICH-123 > probe.txt
expect_failure 'leaks found: 1' bash "$tools/check-secrets.sh"
git add probe.txt
echo 'clean' > probe.txt
expect_failure 'leaks found: 1' bash "$tools/check-secrets.sh"
git add probe.txt
bash "$tools/check-secrets.sh"
