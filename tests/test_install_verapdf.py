"""Exercise installer path validation without downloading anything."""

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "tools/install-verapdf.sh"


@pytest.fixture
def installer_sandbox(tmp_path: Path) -> tuple[dict[str, str], Path]:
    binaries = tmp_path / "bin"
    binaries.mkdir()
    events = tmp_path / "events"
    scripts = {
        "curl": """#!/bin/sh
printf '%s\\n' "$@" > "$CURL_ARGS"
printf 'download\\n' >> "$EVENTS"
printf 'synthetic archive' > installer.zip
""",
        "shasum": """#!/bin/sh
read expected
[ "$expected" = '04415ef3f149526a3048b9889723e81320ddf013bd891bcc7f0f297f3eadcc23  installer.zip' ] || exit 1
printf 'checksum\\n' >> "$EVENTS"
""",
        "unzip": """#!/bin/sh
printf 'extract\\n' >> "$EVENTS"
mkdir -p verapdf-greenfield-1.30.4
cat > verapdf-greenfield-1.30.4/verapdf-install <<'INSTALL'
#!/bin/sh
target=$(sed -n 's|.*<installpath>\\(.*\\)</installpath>.*|\\1|p' "$1")
mkdir -p "$target"
cat > "$target/verapdf" <<'VERSION'
#!/bin/sh
printf 'synthetic veraPDF version\\n'
VERSION
chmod +x "$target/verapdf"
printf 'install\\n' >> "$EVENTS"
INSTALL
""",
    }
    for name, script in scripts.items():
        path = binaries / name
        path.write_text(script)
        path.chmod(0o700)
    env = os.environ | {
        "PATH": f"{binaries}{os.pathsep}{os.defpath}",
        "EVENTS": str(events),
        "CURL_ARGS": str(tmp_path / "curl-args"),
    }
    return env, events


def run_installer(env: dict[str, str], *targets: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["/bin/bash", str(INSTALLER), *targets],
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )


@pytest.mark.parametrize(
    "target",
    [
        "relative",
        "{root}/R&D",
        "{root}/with space",
        "{root}/replacement|text",
        "{root}/./target",
        "{root}/../target",
        "{root}//target",
        "{root}/target/",
        "/",
    ],
)
def test_ungueltige_ziele_laden_nichts_herunter(
    tmp_path: Path, installer_sandbox: tuple[dict[str, str], Path], target: str
) -> None:
    env, events = installer_sandbox
    target = target.format(root=tmp_path.resolve())

    result = run_installer(env, target)

    assert result.returncode == 2
    assert result.stderr.startswith("Installation directory must")
    assert target not in result.stderr
    assert not events.exists()


@pytest.mark.parametrize("kind", ["file", "directory", "symlink", "dangling_symlink"])
def test_belegte_ziele_laden_nichts_herunter(
    tmp_path: Path, installer_sandbox: tuple[dict[str, str], Path], kind: str
) -> None:
    env, events = installer_sandbox
    target = tmp_path.resolve() / "existing"
    if kind == "file":
        target.write_text("synthetic")
    elif kind == "directory":
        target.mkdir()
    else:
        destination = tmp_path.resolve() / "destination"
        if kind == "symlink":
            destination.mkdir()
        target.symlink_to(destination, target_is_directory=True)

    result = run_installer(env, str(target))

    assert result.returncode == 2
    assert result.stderr == "Installation directory must not already exist.\n"
    assert not events.exists()


@pytest.mark.parametrize("kind", ["file", "symlink_to_file", "dangling_symlink"])
def test_ungueltige_vorfahren_laden_nichts_herunter(
    tmp_path: Path, installer_sandbox: tuple[dict[str, str], Path], kind: str
) -> None:
    env, events = installer_sandbox
    ancestor = tmp_path.resolve() / "ancestor"
    if kind == "file":
        ancestor.write_text("synthetic")
    else:
        destination = tmp_path.resolve() / "destination"
        if kind == "symlink_to_file":
            destination.write_text("synthetic")
        ancestor.symlink_to(destination)

    result = run_installer(env, str(ancestor / "nested" / "target"))

    assert result.returncode == 2
    assert result.stderr == "Existing installation ancestors must be searchable directories.\n"
    assert not events.exists()


def test_nicht_durchsuchbarer_vorfahr_laesst_download_aus(
    tmp_path: Path, installer_sandbox: tuple[dict[str, str], Path]
) -> None:
    env, events = installer_sandbox
    ancestor = tmp_path.resolve() / "ancestor"
    ancestor.mkdir()
    ancestor.chmod(0)
    try:
        if os.access(ancestor, os.X_OK):
            pytest.skip("Der Benutzer kann den Ordner trotz fehlender Suchrechte öffnen.")
        result = run_installer(env, str(ancestor / "nested" / "target"))
    finally:
        ancestor.chmod(0o700)

    assert result.returncode == 2
    assert result.stderr == "Existing installation ancestors must be searchable directories.\n"
    assert not events.exists()


@pytest.mark.parametrize("targets", [(), ("one", "two")])
def test_falsche_argumentzahl_laesst_download_aus(
    installer_sandbox: tuple[dict[str, str], Path], targets: tuple[str, ...]
) -> None:
    env, events = installer_sandbox

    result = run_installer(env, *targets)

    assert result.returncode == 2
    assert result.stderr == "Pass one absolute installation directory.\n"
    assert not events.exists()


@pytest.mark.parametrize("parent", ["existing", "symlink", "missing"])
def test_gueltiges_ziel_installiert_mit_lokalem_download_ersatz(
    tmp_path: Path, installer_sandbox: tuple[dict[str, str], Path], parent: str
) -> None:
    env, events = installer_sandbox
    directory = tmp_path.resolve() / "parent"
    if parent == "existing":
        directory.mkdir()
    elif parent == "symlink":
        destination = tmp_path.resolve() / "destination"
        destination.mkdir()
        directory.symlink_to(destination, target_is_directory=True)
    target = directory / "vera-1.30_test"

    result = run_installer(env, str(target))

    assert result.returncode == 0, result.stderr
    assert result.stdout == "synthetic veraPDF version\n"
    assert events.read_text().splitlines() == ["download", "checksum", "extract", "install"]
    curl_args = Path(env["CURL_ARGS"]).read_text().splitlines()
    assert curl_args[curl_args.index("--proto") + 1] == "=https"
    assert curl_args[curl_args.index("--proto-redir") + 1] == "=https"
    assert (
        "https://software.verapdf.org/releases/1.30/verapdf-greenfield-1.30.4-installer.zip"
        in curl_args
    )
    assert (target / "verapdf").is_file()
