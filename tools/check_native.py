"""Exercise the installed service using only a disposable database and local HTTP."""

import json
import os
import socket
import subprocess
import sys
import time
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener


def service_environment(database_url: str, directory: Path) -> dict[str, str]:
    return {
        "PATH": os.defpath,
        "HOME": str(directory),
        "DATABASE_URL": database_url,
        "ARCHIVE_ROOT": str(directory / "archive"),
        "UI_ENABLED": "false",
    }


def run_cli(directory: Path, environment: dict[str, str], *arguments: str) -> str:
    executable = Path(sys.executable).with_name("invoices")
    result = subprocess.run(
        [str(executable), *arguments],
        cwd=directory,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    if result.returncode:
        # CLI output may contain credentials or database connection information.
        raise RuntimeError(f"Installed CLI failed: {arguments[0]}")
    return result.stdout


def fetch(url: str, key: str | None = None) -> tuple[int, bytes]:
    headers = {"X-API-Key": key} if key else {}
    opener = build_opener(ProxyHandler({}))
    try:
        with opener.open(Request(url, headers=headers), timeout=2) as response:
            return response.status, response.read()
    except HTTPError as error:
        return error.code, error.read()


@contextmanager
def serve(directory: Path, environment: dict[str, str]) -> Generator[str]:
    # Inherit the listening socket so that no other process can claim the port.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(128)
        port = listener.getsockname()[1]
        process = subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-m",
                "uvicorn",
                "invoices.api:create_app",
                "--factory",
                "--fd",
                str(listener.fileno()),
                "--no-access-log",
                "--log-level",
                "warning",
            ],
            cwd=directory,
            env=environment,
            pass_fds=(listener.fileno(),),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        base_url = f"http://127.0.0.1:{port}"
        try:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline and process.poll() is None:
                try:
                    if fetch(base_url + "/openapi.json")[0] == 200:
                        break
                except OSError:
                    pass
                time.sleep(0.1)
            else:
                raise RuntimeError("Installed server did not start")
            yield base_url
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def verify_issuer(base_url: str, key: str, profile: dict[str, object]) -> bytes:
    status, body = fetch(base_url + "/v1/issuer", key)
    if status != 200 or any(
        json.loads(body)["profile"].get(key) != value for key, value in profile.items()
    ):
        raise RuntimeError("Installed API did not return the persisted issuer")
    if fetch(base_url + "/v1/issuer")[0] != 401:
        raise RuntimeError("Installed API accepted a request without a key")
    for path in ("/ui/", "/ui/app.js", "/ui/style.css"):
        if fetch(base_url + path)[0] != 404:
            raise RuntimeError("UI routes are available with UI disabled")
    return body


def check_installation(directory: Path, database_url: str, profile_path: Path) -> None:
    environment = service_environment(database_url, directory)
    profile = json.loads(profile_path.read_text())
    run_cli(directory, environment, "migrate")
    run_cli(directory, environment, "check-db")
    issuer = json.loads(run_cli(directory, environment, "create-issuer", str(profile_path)))
    credentials = json.loads(
        run_cli(directory, environment, "create-key", issuer["issuer_id"], "--scope", "issuer:read")
    )
    with serve(directory, environment) as base_url:
        original = verify_issuer(base_url, credentials["key"], profile)
    run_cli(directory, environment, "migrate")
    run_cli(directory, environment, "check-db")
    with serve(directory, environment) as base_url:
        if verify_issuer(base_url, credentials["key"], profile) != original:
            raise RuntimeError("Issuer changed after migration and restart")


if __name__ == "__main__":
    root = Path.cwd()
    check_installation(root, f"sqlite:///{root / 'data' / 'invoices.db'}", Path(sys.argv[1]))
    print("Native SQLite installation and restart passed.")
