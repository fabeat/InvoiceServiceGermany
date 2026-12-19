#!/usr/bin/env bash
set -euo pipefail

tools=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT

# Keep the test independent of the caller's repository and configuration.
unset SECRETS_BASE GIT_DIR GIT_INDEX_FILE GIT_WORK_TREE GIT_COMMON_DIR \
    GIT_OBJECT_DIRECTORY GIT_ALTERNATE_OBJECT_DIRECTORIES GITLEAKS_CONFIG GITLEAKS_CONFIG_TOML
export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null

init_repo() {
    git init -q -b main "$1"
    cd -- "$1"
    git config user.name Test
    git config user.email test@example.invalid
    git config commit.gpgsign false
    git config core.hooksPath /dev/null
}

commit_all() {
    git add -A
    git commit -qm "$1"
}

expect_failure() {
    local expected=$1
    shift
    if "$@" > "$scratch/output" 2>&1 || ! grep -Fq "$expected" "$scratch/output"; then
        echo "Expected failure containing: $expected" >&2
        cat "$scratch/output" >&2
        exit 1
    fi
    if grep -Fq 'VERTRAULICH-123' "$scratch/output"; then
        echo "The scanner exposed a test value." >&2
        exit 1
    fi
}

check() {
    bash "$tools/check-secrets.sh"
}

write_probe() {
    printf '%s="%s"\n' secret VERTRAULICH-123 > probe.txt
}

init_repo "$scratch/history"
echo clean > readme.txt
commit_all initial
base=$(git rev-parse HEAD)
SECRETS_BASE=all check

# Unrelated branches are outside the current branch's history.
git checkout -qb unrelated
write_probe
commit_all unrelated-leak
git checkout -q main
SECRETS_BASE=all check
git branch -D unrelated >/dev/null

# The working tree and index must each be checked independently.
write_probe
expect_failure 'leaks found: 1' check
git add probe.txt
echo clean > probe.txt
expect_failure 'leaks found: 1' check
rm probe.txt
git reset -q HEAD -- probe.txt
check

# Git attributes can mark ordinary text as binary in both the index and history.
(
    init_repo "$scratch/binary-attribute"
    echo 'probe.txt binary' > .gitattributes
    echo initial > readme.txt
    commit_all initial
    binary_base=$(git rev-parse HEAD)
    write_probe
    git add probe.txt
    echo clean > probe.txt
    expect_failure 'leaks found: 1' check
    git commit -qm binary-introduced
    rm probe.txt
    commit_all binary-removed
    expect_failure 'leaks found: 1' env SECRETS_BASE="$binary_base" bash "$tools/check-secrets.sh"
)

write_probe
commit_all introduced
old=$(git rev-parse HEAD)
rm probe.txt
commit_all removed

# A clean tip must not conceal a leak in an earlier commit.
expect_failure 'leaks found: 1' check
expect_failure 'leaks found: 1' env SECRETS_BASE="$base" bash "$tools/check-secrets.sh"
expect_failure 'leaks found: 1' env SECRETS_BASE=all bash "$tools/check-secrets.sh"
SECRETS_BASE="$old" check
git update-ref refs/remotes/origin/main "$base"
expect_failure 'leaks found: 1' check
git update-ref -d refs/remotes/origin/main

expect_failure 'SECRETS_BASE must be' env SECRETS_BASE= bash "$tools/check-secrets.sh"
expect_failure 'does not resolve to a commit' env SECRETS_BASE=missing-ref bash "$tools/check-secrets.sh"
expect_failure 'does not resolve to a commit' env SECRETS_BASE=--all bash "$tools/check-secrets.sh"

# An exact historical fingerprint must not permit the same value in a new commit.
printf '%s:probe.txt:generic-api-key:1\n' "$old" > .gitleaksignore
commit_all historical-fingerprint
SECRETS_BASE=all check
write_probe
commit_all reintroduced
rm probe.txt
commit_all removed-again
expect_failure 'leaks found: 1' env SECRETS_BASE=all bash "$tools/check-secrets.sh"
expect_failure 'leaks found: 1' env SECRETS_BASE="$old" bash "$tools/check-secrets.sh"

# A staged configuration removed from the working tree cannot disable the rules.
(
    init_repo "$scratch/staged-config"
    echo initial > readme.txt
    commit_all initial
    printf '[[rules]]\nid = "never-match"\nregex = "NOT-A-REAL-SECRET"\n' > .gitleaks.toml
    write_probe
    git add .gitleaks.toml probe.txt
    rm .gitleaks.toml
    echo clean > probe.txt
    expect_failure 'leaks found: 1' check
)

# Neither a symlink nor a symlinked parent may expose files outside the repository.
(
    init_repo "$scratch/symlinks"
    mkdir tracked "$scratch/outside"
    echo clean > tracked/file.txt
    commit_all initial
    printf '%s="%s"\n' secret VERTRAULICH-123 > "$scratch/outside/file.txt"
    rm -r tracked
    ln -s "$scratch/outside" tracked
    ln -s "$scratch/outside/file.txt" link.txt
    git add link.txt
    check
)

# A conflict leaves several index stages even after the working file is cleaned.
(
    init_repo "$scratch/conflict"
    echo initial > file.txt
    commit_all initial
    git checkout -qb side
    echo side > file.txt
    commit_all side
    git checkout -q main
    echo main > file.txt
    commit_all main
    if git merge -q side >/dev/null 2>&1; then
        echo "Expected a merge conflict." >&2
        exit 1
    fi
    echo clean > file.txt
    expect_failure 'requires a resolved Git index' check
)

# A shallow clone cannot establish that the requested range is complete.
git clone -q --depth=1 "file://$PWD" "$scratch/shallow"
(
    cd -- "$scratch/shallow"
    expect_failure 'requires a complete Git history' env SECRETS_BASE=HEAD bash "$tools/check-secrets.sh"
)

# A root commit is included in the all-history scan.
init_repo "$scratch/root"
write_probe
commit_all root-leak
rm probe.txt
commit_all removed
expect_failure 'leaks found: 1' env SECRETS_BASE=all bash "$tools/check-secrets.sh"

# A merge can introduce content absent from either parent.
init_repo "$scratch/merge"
echo initial > readme.txt
commit_all initial
base=$(git rev-parse HEAD)
git checkout -qb side
echo side > side.txt
commit_all side
git checkout -q main
echo main > main.txt
commit_all main
git merge -q --no-ff --no-commit side
write_probe
commit_all merge-resolution
rm probe.txt
commit_all removed
expect_failure 'leaks found: 1' env SECRETS_BASE="$base" bash "$tools/check-secrets.sh"

# An unborn HEAD or a missing historical object must never produce a clean scan.
init_repo "$scratch/broken"
expect_failure 'requires a valid HEAD commit' env SECRETS_BASE=all bash "$tools/check-secrets.sh"
echo historical > old.txt
commit_all initial
object=$(git rev-parse HEAD:old.txt)
rm old.txt
commit_all removed
rm -f -- ".git/objects/${object:0:2}/${object:2}"
expect_failure 'Secret history scan failed' env SECRETS_BASE=all bash "$tools/check-secrets.sh"

echo "Secret history checks passed."
