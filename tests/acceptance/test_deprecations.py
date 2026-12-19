import json
import shutil
import subprocess
import warnings
from pathlib import Path
from textwrap import dedent

import pyright
import pytest


def test_pyright_meldet_veraltete_kontextmanager_typen(tmp_path: Path) -> None:
    project = Path(__file__).resolve().parents[2]
    node = shutil.which("node")
    assert node is not None, "Node.js wird für die Pyright-Prüfung benötigt."
    bundled_pyright = Path(pyright.__file__).parent / "dist" / "index.js"
    assert bundled_pyright.is_file(), "Die mitgelieferte Pyright-Version fehlt."
    source = dedent(
        """\
        from collections.abc import AsyncGenerator, AsyncIterator, Generator, Iterator
        from contextlib import asynccontextmanager, contextmanager

        @contextmanager
        def old_sync() -> Iterator[int]:
            yield 1

        @asynccontextmanager
        async def old_async() -> AsyncIterator[int]:
            yield 1

        @contextmanager
        def new_sync() -> Generator[int]:
            yield 1

        @asynccontextmanager
        async def new_async() -> AsyncGenerator[int]:
            yield 1
        """
    )
    probe = tmp_path / "context_managers.py"
    probe.write_text(source)
    result = subprocess.run(
        [
            node,
            str(bundled_pyright),
            "--project",
            str(project / "pyproject.toml"),
            "--outputjson",
            str(probe),
        ],
        cwd=project,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 1, result.stdout + result.stderr
    diagnostics = json.loads(result.stdout)["generalDiagnostics"]
    assert all(Path(diagnostic["file"]).samefile(probe) for diagnostic in diagnostics)
    assert [
        (diagnostic["range"]["start"]["line"], diagnostic.get("rule"), diagnostic["severity"])
        for diagnostic in diagnostics
    ] == [
        (source.splitlines().index("@contextmanager"), "reportDeprecated", "error"),
        (source.splitlines().index("@asynccontextmanager"), "reportDeprecated", "error"),
    ]


@pytest.mark.parametrize(
    "warn_type", [DeprecationWarning, PendingDeprecationWarning, FutureWarning]
)
def test_veralterungswarnungen_sind_fehler(warn_type: type[Warning]) -> None:
    with pytest.raises(warn_type):
        warnings.warn("Synthetic deprecation warning", warn_type, stacklevel=1)
