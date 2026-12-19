#!/usr/bin/env bash
set -euo pipefail

unset GITLEAKS_CONFIG GITLEAKS_CONFIG_TOML

for tool in git gitleaks tar mktemp; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "Secret scanning requires $tool." >&2
        exit 1
    fi
done

cd -- "$(git rev-parse --show-toplevel)"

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

# Snapshots can contain a repository configuration. Always use the built-in rules.
printf '[extend]\nuseDefault = true\n' > "$snapshot/default.toml"
options+=(--config "$snapshot/default.toml")
mkdir "$snapshot/empty-ignore"
dir_options=(--gitleaks-ignore-path "$snapshot/empty-ignore")

# An unresolved index has multiple versions of a path and cannot be scanned safely.
unmerged=$(git ls-files --unmerged)
if [[ -n "$unmerged" ]]; then
    echo "Secret scanning requires a resolved Git index." >&2
    exit 1
fi

index_snapshot="$snapshot/index"
worktree_snapshot="$snapshot/worktree"
mkdir -p -- "$index_snapshot" "$worktree_snapshot"

# Both Git sources use NUL-delimited raw records and unfiltered blob contents.
copy_git_blobs() {
    local destination=$1 layout=$2 metadata file new_mode new_object target count=0
    while IFS= read -r -d '' metadata; do
        IFS= read -r -d '' file || return 1
        [[ "$metadata" == :* ]] || return 1
        read -r _ new_mode _ new_object _ <<< "${metadata#:}" || return 1
        [[ "$new_object" =~ ^[0-9a-f]{40,64}$ ]] || return 1
        case "$new_mode" in
            100644|100755) ;;
            *) continue ;;
        esac
        case "$file" in
            /*|..|../*|*/..|*/../*)
                echo "Unsafe path in Git." >&2
                return 1
                ;;
        esac
        count=$((count + 1))
        case "$layout" in
            path) target="$destination/$file" ;;
            flat) target="$destination/$count.txt" ;;
            *) return 1 ;;
        esac
        mkdir -p -- "${target%/*}" || return 1
        git cat-file blob "$new_object" > "$target" || return 1
    done
}

git diff --cached --raw --no-color --no-abbrev --no-renames --no-ext-diff --no-textconv \
    --diff-filter=ACMRT -z | copy_git_blobs "$index_snapshot" path
gitleaks dir "${options[@]}" "${dir_options[@]}" "$index_snapshot"

# Never follow a symlink in a parent directory of a tracked path.
is_regular_worktree_file() {
    local remaining=$1 prefix=
    while [[ "$remaining" == */* ]]; do
        prefix="${prefix}${remaining%%/*}/"
        [[ ! -L "${prefix%/}" ]] || return 1
        remaining=${remaining#*/}
    done
    [[ -f "$1" && ! -L "$1" ]]
}

git ls-files -z --cached --others --exclude-standard | while IFS= read -r -d '' file; do
    if is_regular_worktree_file "$file"; then
        printf '%s\0' "$file"
    fi
done | COPYFILE_DISABLE=1 tar -cf - --null -T - | COPYFILE_DISABLE=1 tar -xf - -C "$worktree_snapshot"
gitleaks dir "${options[@]}" "${dir_options[@]}" "$worktree_snapshot"

# Scan each commit's patch, including changes introduced by a merge resolution.
# Gitleaks can return success when its Git subprocess reports an error.
# Treat warnings and errors from the history scan as a failed check.
history_log="$snapshot/.history-scan.log"
if ! gitleaks git "${options[@]}" --log-level=warn \
    --log-opts="--full-history --root --text --no-color --no-ext-diff --no-textconv --no-renames --diff-merges=first-parent $range" . \
    2> "$history_log"; then
    cat "$history_log" >&2
    exit 1
fi
if [[ -s "$history_log" ]]; then
    cat "$history_log" >&2
    echo "Secret history scan failed." >&2
    exit 1
fi

# Gitleaks 8.30.1 skips SVG files by extension, including SVGs containing text.
# Flat names avoid path-based exclusions and filename-length limits in the copies.
svg_snapshot="$snapshot/svg"
mkdir -p -- "$svg_snapshot"

copy_svg_snapshot() {
    local source=$1 destination=$2 file count=0
    mkdir -p -- "$destination"
    find "$source" -type f -iname '*.svg' -print0 | while IFS= read -r -d '' file; do
        count=$((count + 1))
        cp "$file" "$destination/$count.txt" || exit 1
    done
}

copy_svg_snapshot "$index_snapshot" "$svg_snapshot/index"
copy_svg_snapshot "$worktree_snapshot" "$svg_snapshot/worktree"

# First-parent merge diffs also include content created during conflict resolution.
if ! git log --format= --raw --no-abbrev -z --no-color --no-renames --full-history \
    --root --diff-merges=first-parent --no-ext-diff --no-textconv --no-notes \
    --no-show-signature --no-decorate --diff-filter=ACMRT "$range" \
    -- ':(icase,glob)**/*.svg' | copy_git_blobs "$svg_snapshot/history" flat; then
    echo "Secret SVG history scan failed." >&2
    exit 1
fi

gitleaks dir "${options[@]}" "${dir_options[@]}" "$svg_snapshot"
