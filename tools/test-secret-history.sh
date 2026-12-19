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

# SVGs are skipped by Gitleaks by default, even when they contain XML text.
(
    init_repo "$scratch/svg"
    echo initial > readme.txt
    commit_all initial
    svg_base=$(git rev-parse HEAD)
    mkdir -p assets
    printf '<svg><!-- %s="%s" --></svg>\n' secret VERTRAULICH-123 > assets/probe.SvG
    expect_failure 'leaks found:' check
    git add assets/probe.SvG
    echo '<svg></svg>' > assets/probe.SvG
    expect_failure 'leaks found:' check
    git commit -qm svg-introduced
    svg_introduced=$(git rev-parse HEAD)
    rm assets/probe.SvG
    commit_all svg-removed
    expect_failure 'leaks found:' env SECRETS_BASE="$svg_base" bash "$tools/check-secrets.sh"
    expect_failure 'leaks found:' env SECRETS_BASE=all bash "$tools/check-secrets.sh"
    SECRETS_BASE="$svg_introduced" check
)

# Long SVG names and normally excluded directories must remain scannable.
(
    init_repo "$scratch/svg-long"
    echo initial > readme.txt
    commit_all initial
    svg_base=$(git rev-parse HEAD)
    mkdir node_modules
    long_name=$(printf '%0251d' 0).svg
    printf '<svg><!-- %s="%s" --></svg>\n' secret VERTRAULICH-123 > "node_modules/$long_name"
    expect_failure 'leaks found:' check
    git add -f -- "node_modules/$long_name"
    echo '<svg></svg>' > "node_modules/$long_name"
    expect_failure 'leaks found:' check
    git commit -qm svg-introduced
    rm "node_modules/$long_name"
    commit_all svg-removed
    expect_failure 'leaks found:' env SECRETS_BASE="$svg_base" bash "$tools/check-secrets.sh"

    # A failed Git producer or blob read must fail the scan even without findings.
    real_git=$(command -v git)
    mkdir "$scratch/failing-bin"
    cat > "$scratch/failing-bin/git" <<'EOF'
#!/usr/bin/env bash
if [[ ${FAIL_GIT_STEP:-} == log && ${1:-} == log && ${2:-} == --format= ]] ||
   [[ ${FAIL_GIT_STEP:-} == blob && ${1:-} == cat-file && ${2:-} == blob ]]; then
    exit 23
fi
exec "$REAL_GIT" "$@"
EOF
    chmod +x "$scratch/failing-bin/git"
    for failure in log blob; do
        expect_failure 'Secret SVG history scan failed.' env \
            REAL_GIT="$real_git" FAIL_GIT_STEP="$failure" PATH="$scratch/failing-bin:$PATH" \
            SECRETS_BASE="$svg_base" bash "$tools/check-secrets.sh"
    done
)

# SVG symlinks and symlinked parents must not expose external files.
(
    init_repo "$scratch/svg-symlinks"
    mkdir tracked "$scratch/svg-outside"
    echo '<svg></svg>' > tracked/file.svg
    commit_all initial
    printf '<svg><!-- %s="%s" --></svg>\n' secret VERTRAULICH-123 > "$scratch/svg-outside/file.svg"
    rm -r tracked
    ln -s "$scratch/svg-outside" tracked
    ln -s "$scratch/svg-outside/file.svg" link.SVG
    git add link.SVG
    check
)

# SVG blobs remain visible when attributes mark them as binary, including merges.
(
    init_repo "$scratch/svg-merge"
    echo '*.svg binary' > .gitattributes
    echo initial > readme.txt
    commit_all initial
    svg_base=$(git rev-parse HEAD)
    git checkout -qb side
    echo side > side.txt
    commit_all side
    git checkout -q main
    echo main > main.txt
    commit_all main
    git merge -q --no-ff --no-commit side
    printf '<svg><!-- %s="%s" --></svg>\n' secret VERTRAULICH-123 > probe.svg
    git add probe.svg
    echo '<svg></svg>' > probe.svg
    expect_failure 'leaks found:' check
    git commit -qm svg-merge-resolution
    rm probe.svg
    commit_all svg-removed
    expect_failure 'leaks found:' env SECRETS_BASE="$svg_base" bash "$tools/check-secrets.sh"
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
