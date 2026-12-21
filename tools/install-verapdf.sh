#!/usr/bin/env bash
# Install only the CLI in an empty absolute path for the offline proof.
set -euo pipefail
if [[ $# -ne 1 ]]; then
  echo 'Pass one absolute installation directory.' >&2
  exit 2
fi
target=$1
if [[ ! "$target" =~ ^/[a-zA-Z0-9_./-]+$ ]]; then
  echo 'Installation directory must be an absolute path with safe characters.' >&2
  exit 2
fi
case "$target" in
  *//*|*/./*|*/../*|*/.|*/..|*/)
    echo 'Installation directory must not contain empty or relative path components.' >&2
    exit 2
    ;;
esac
if [[ -e "$target" || -L "$target" ]]; then
  echo 'Installation directory must not already exist.' >&2
  exit 2
fi
# Check from the root so an inaccessible ancestor cannot appear to be missing.
ancestor=
remaining=${target#/}
while [[ "$remaining" == */* ]]; do
  component=${remaining%%/*}
  remaining=${remaining#*/}
  ancestor="$ancestor/$component"
  if [[ -e "$ancestor" || -L "$ancestor" ]]; then
    if [[ ! -d "$ancestor" || ! -x "$ancestor" ]]; then
      echo 'Existing installation ancestors must be searchable directories.' >&2
      exit 2
    fi
  else
    break
  fi
done
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
sed "s|INSTALL_DIR|$target|g" "$(dirname "$0")/verapdf-install.xml" > "$scratch/auto.xml"
cd "$scratch"
curl --proto '=https' --proto-redir '=https' --fail --location --silent --show-error --retry 2 \
  https://software.verapdf.org/releases/1.30/verapdf-greenfield-1.30.4-installer.zip \
  --output installer.zip
echo '04415ef3f149526a3048b9889723e81320ddf013bd891bcc7f0f297f3eadcc23  installer.zip' | shasum -a 256 -c -
unzip -q installer.zip
sh verapdf-greenfield-1.30.4/verapdf-install "$scratch/auto.xml"
"$target/verapdf" --version
