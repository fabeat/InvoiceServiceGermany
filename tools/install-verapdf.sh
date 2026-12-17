#!/usr/bin/env bash
# Install only the CLI in an empty absolute path for the offline proof.
set -euo pipefail
target=${1:?Pass an absolute installation directory}
[[ "$target" =~ ^/[a-zA-Z0-9_./-]+$ && ! -e "$target" ]]
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
sed "s|INSTALL_DIR|$target|g" "$(dirname "$0")/verapdf-install.xml" > "$scratch/auto.xml"
cd "$scratch"
curl --fail --location --silent --show-error --retry 2 \
  https://software.verapdf.org/releases/1.30/verapdf-greenfield-1.30.4-installer.zip \
  --output installer.zip
echo '04415ef3f149526a3048b9889723e81320ddf013bd891bcc7f0f297f3eadcc23  installer.zip' | shasum -a 256 -c -
unzip -q installer.zip
sh verapdf-greenfield-1.30.4/verapdf-install "$scratch/auto.xml"
"$target/verapdf" --version
