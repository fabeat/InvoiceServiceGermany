import os
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

import typst

_BUNDLED = Path(__file__).with_name("fonts")
_SYSTEM = (
    Path("/System/Library/Fonts/Supplemental"),
    Path("/usr/share/fonts/truetype/msttcorefonts"),
)


def plain_fonts() -> tuple[typst.Fonts, bytes]:
    return _load(os.getenv("INVOICE_ARIAL_DIR"))


def _fonts(directory: Path) -> typst.Fonts:
    return typst.Fonts(
        include_system_fonts=False, include_embedded_fonts=False, font_paths=[str(directory)]
    )


def _faces(directory: Path, family: str) -> dict[int, list[Path]]:
    if not directory.is_dir():
        return {}
    faces: dict[int, list[Path]] = {}
    for face in _fonts(directory).fonts():
        if (
            face.family == family
            and face.path
            and face.style == "normal"
            and face.stretch == 1
            and face.weight in (400, 700)
        ):
            faces.setdefault(face.weight, []).append(Path(face.path))
    return {weight: sorted(paths) for weight, paths in faces.items()}


@lru_cache(maxsize=1)
def _load(configured: str | None) -> tuple[typst.Fonts, bytes]:
    bundled = _faces(_BUNDLED, "Liberation Sans")
    if not all(weight in bundled for weight in (400, 700)):
        raise OSError("No complete invoice fallback font family available")

    directories = (Path(configured),) if configured else _SYSTEM
    paths = [str(_BUNDLED)]
    families = [bundled]
    for directory in directories:
        arial = _faces(directory, "Arial")
        if all(weight in arial for weight in (400, 700)):
            paths.append(str(directory))
            families.append(arial)
            break

    digest = sha256()
    for faces in families:
        for weight in (400, 700):
            for path in faces[weight]:
                digest.update(path.read_bytes())
    fonts = typst.Fonts(include_system_fonts=False, include_embedded_fonts=False, font_paths=paths)
    return fonts, digest.digest()
