#!/usr/bin/env bash
set -euo pipefail

options=(--no-banner --redact=100 --ignore-gitleaks-allow)

# A shallow boundary can hide commits in the requested range.
if [[ $(git rev-parse --is-shallow-repository) != false ]]; then
    echo "Secret scanning requires a complete Git history." >&2
    exit 1
fi

if ! git rev-parse --verify --quiet 'HEAD^{commit}' >/dev/null; then
    echo "Secret scanning requires a valid HEAD commit." >&2
    exit 1
fi

if [[ ${SECRETS_BASE+x} ]]; then
    if [[ -z "$SECRETS_BASE" ]]; then
        echo "SECRETS_BASE must be a commit or 'all'." >&2
        exit 1
    elif [[ "$SECRETS_BASE" == all ]]; then
        range=HEAD
    elif base=$(git rev-parse --verify --quiet --end-of-options "$SECRETS_BASE^{commit}"); then
        range="$base..HEAD"
    else
        echo "SECRETS_BASE does not resolve to a commit." >&2
        exit 1
    fi
else
    range=HEAD
    # Compare local work with the main branch when it has a distinct merge base.
    for ref in refs/remotes/origin/main refs/heads/main; do
        if git rev-parse --verify --quiet "$ref^{commit}" >/dev/null; then
            if base=$(git merge-base "$ref" HEAD) && [[ "$base" != "$(git rev-parse HEAD)" ]]; then
                range="$base..HEAD"
            fi
            break
        fi
    done
fi

snapshot=$(mktemp -d)
trap 'rm -rf -- "$snapshot"' EXIT

# Check the index independently so an unstaged edit cannot conceal a staged leak.
gitleaks git --pre-commit --staged "${options[@]}" .
git ls-files -z --cached --others --exclude-standard | while IFS= read -r -d '' file; do
    if [[ -f "$file" && ! -L "$file" ]]; then
        printf '%s\0' "$file"
    fi
done | tar -cf - --null -T - | tar -xf - -C "$snapshot"
gitleaks dir "${options[@]}" "$snapshot"

# Scan each commit's patch, including changes introduced by a merge resolution.
# Gitleaks can return success when its Git subprocess reports an error.
# Treat warnings and errors from the history scan as a failed check.
history_log="$snapshot/.history-scan.log"
if ! gitleaks git "${options[@]}" --log-level=warn \
    --log-opts="--full-history --root --no-ext-diff --no-textconv --no-renames --diff-merges=first-parent $range" . \
    2> "$history_log"; then
    cat "$history_log" >&2
    exit 1
fi
if [[ -s "$history_log" ]]; then
    cat "$history_log" >&2
    echo "Secret history scan failed." >&2
    exit 1
fi
