import re
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from textwrap import dedent

import pytest

CLI_WITHOUT_NETWORK = dedent(
    """\
    import os
    import runpy
    import sys

    def reject_network(event, args):
        blocked = event in {
            "socket.connect", "socket.getaddrinfo", "socket.gethostbyname",
            "socket.gethostbyaddr", "socket.sendto", "socket.sendmsg",
        }
        if event == "socket.bind" and args[1][0] not in {"::1", "127.0.0.1"}:
            blocked = True
        if blocked:
            os.write(2, f"UNEXPECTED_NETWORK_ACCESS {event}\\n".encode())
            raise RuntimeError("Network access is forbidden")

    sys.addaudithook(reject_network)
    sys.argv = sys.argv[1:]
    runpy.run_path(sys.argv[0], run_name="__main__")
    """
)


def assert_safe_audit_error(tmp_path: Path, database_url: str) -> None:
    launcher = Path(sys.executable).with_name("invoices")
    environment = {
        "DATABASE_URL": database_url,
        "ARCHIVE_ROOT": str(tmp_path / "archive"),
        "HOME": str(tmp_path),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONUTF8": "1",
    }
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            CLI_WITHOUT_NETWORK,
            str(launcher),
            "check-archive",
            "11111111-1111-4111-8111-111111111111",
        ],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )

    assert result.returncode == 2
    assert result.stdout == ""
    assert re.fullmatch(r"Lokale Archivprüfung nicht möglich\.(?: [^\n]+)?\n", result.stderr)
    for private_value in (
        database_url,
        "SYNTHETIC_SECRET",
        "synthetic_user",
        "database.invalid",
        "Traceback",
        "UNEXPECTED_NETWORK_ACCESS",
    ):
        assert private_value not in result.stderr


@pytest.mark.parametrize(
    "database_url",
    [
        pytest.param("SYNTHETIC_SECRET-invalid-url", id="ungueltige-url"),
        pytest.param(
            "postgresql://synthetic_user:SYNTHETIC_SECRET@database.invalid/invoices_test",
            id="nicht_unterstuetzter_dialekt",
        ),
        pytest.param(
            "mysql+pymysql://synthetic_user:SYNTHETIC_SECRET@database.invalid:ungueltig/invoices_test",
            id="ungueltiger_port",
        ),
        pytest.param(
            "mysql+pymysql://synthetic_user:SYNTHETIC_SECRET@database.invalid:65536/invoices_test",
            id="port_ausserhalb_des_bereichs",
        ),
        pytest.param(
            "mysql+missingdriver://synthetic_user:SYNTHETIC_SECRET@database.invalid/invoices_test",
            id="fehlender_treiber",
        ),
    ],
)
def test_ungueltige_datenbankkonfiguration_bleibt_vertraulich(
    tmp_path: Path, database_url: str
) -> None:
    assert_safe_audit_error(tmp_path, database_url)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("option", ["cached_statements", "detect_types"])
def test_zu_grosse_sqlite_option_laesst_datenbank_unveraendert(tmp_path: Path, option: str) -> None:
    database = tmp_path / "synthetic.db"
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("CREATE TABLE sample (value TEXT NOT NULL)")
        connection.execute("INSERT INTO sample VALUES ('synthetic')")
        connection.commit()
    original = database.read_bytes()
    database_url = f"sqlite:///{database}?{option}={'9' * 80}"

    assert_safe_audit_error(tmp_path, database_url)
    assert set(tmp_path.iterdir()) == {database}
    assert database.read_bytes() == original
