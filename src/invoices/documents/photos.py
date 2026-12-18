"""Validate and prepare static image attachments in an isolated process."""

import os
import struct
import subprocess
import sys
import tempfile
from collections.abc import Buffer, Iterator
from io import BytesIO
from pathlib import Path
from threading import BoundedSemaphore
from typing import BinaryIO

_MAX_FILE = 5 * 1024 * 1024
_MAX_PREVIEW = 12 * 1024 * 1024
_MAX_OUTPUT = _MAX_FILE + _MAX_PREVIEW + 12
_MAX_PIXELS = 50_000_000
_MAX_DIMENSION = 16_384
_MAX_EDGE = 1800
_TIMEOUT = 15
_WORKERS = BoundedSemaphore(2)
_MAGIC = b"IMG1"
_UINT = struct.Struct(">I")
_PNG = b"\x89PNG\r\n\x1a\n"
_JPEG = b"\xff\xd8"
_MIMES = frozenset({"image/jpeg", "image/png", "image/heic", "image/heif"})
_HEIF_BRANDS = {b"heic", b"heix", b"heim", b"heis", b"mif1"}
_SEQUENCE_BRANDS = {b"hevc", b"hevx", b"hevm", b"hevs", b"msf1", b"avif", b"avis"}


class _OutputTooLarge(ValueError):
    """The encoded image exceeds its permitted size."""


class _BoundedBuffer(BytesIO):
    def __init__(self, limit: int):
        super().__init__()
        self.limit = limit

    def write(self, data: Buffer, /) -> int:
        if self.tell() + memoryview(data).nbytes > self.limit:
            raise _OutputTooLarge()
        return super().write(data)


def _dimensions(width: int, height: int) -> None:
    if (
        not 1 <= width <= _MAX_DIMENSION
        or not 1 <= height <= _MAX_DIMENSION
        or width * height > _MAX_PIXELS
    ):
        raise ValueError("Invalid image dimensions")


def _png_dimensions(data: bytes) -> tuple[int, int]:
    if not data.startswith(_PNG) or len(data) < 33 or data[12:16] != b"IHDR":
        raise ValueError("Invalid PNG")
    width, height = struct.unpack(">II", data[16:24])
    _dimensions(width, height)
    offset = 8
    chunks = 0
    while offset + 12 <= len(data):
        if chunks >= 10_000:
            raise ValueError("Too many PNG chunks")
        chunks += 1
        length = _UINT.unpack_from(data, offset)[0]
        kind = data[offset + 4 : offset + 8]
        end = offset + 12 + length
        if end > len(data) or kind in {b"acTL", b"fcTL", b"fdAT"}:
            raise ValueError("Invalid or animated PNG")
        if kind == b"IEND":
            if length or end != len(data):
                raise ValueError("Invalid PNG end")
            return width, height
        offset = end
    raise ValueError("Missing PNG end")


def _jpeg_dimensions(data: bytes) -> tuple[int, int]:
    if not data.startswith(_JPEG):
        raise ValueError("Invalid JPEG")
    offset = 2
    dimensions = None
    scan_seen = False
    segments = 0
    while offset < len(data):
        if segments >= 10_000:
            raise ValueError("Too many JPEG segments")
        segments += 1
        if data[offset] != 0xFF:
            raise ValueError("Invalid JPEG marker")
        while offset < len(data) and data[offset] == 0xFF:
            offset += 1
        if offset == len(data):
            break
        marker = data[offset]
        offset += 1
        if marker == 0xD9:
            if offset != len(data) or dimensions is None or not scan_seen:
                raise ValueError("Invalid JPEG end")
            return dimensions
        if marker in {0x00, 0x01, 0xD8} or 0xD0 <= marker <= 0xD7:
            raise ValueError("Invalid JPEG marker")
        if offset + 2 > len(data):
            break
        length = struct.unpack_from(">H", data, offset)[0]
        end = offset + length
        if length < 2 or end > len(data):
            raise ValueError("Invalid JPEG segment")
        if marker == 0xE2 and data[offset + 2 : offset + 6] == b"MPF\x00":
            raise ValueError("Multi-picture JPEG")
        if 0xC0 <= marker <= 0xCF and marker not in {0xC4, 0xC8, 0xCC}:
            if length < 8 or dimensions is not None:
                raise ValueError("Invalid JPEG frame")
            height, width = struct.unpack_from(">HH", data, offset + 3)
            _dimensions(width, height)
            dimensions = (width, height)
        offset = end
        if marker == 0xDA:
            scan_seen = True
            # Entropy data may contain escaped FF bytes and restart markers.
            while True:
                start = data.find(b"\xff", offset)
                if start < 0:
                    raise ValueError("Truncated JPEG scan")
                offset = start + 1
                while offset < len(data) and data[offset] == 0xFF:
                    offset += 1
                if offset == len(data):
                    raise ValueError("Truncated JPEG scan")
                code = data[offset]
                if code == 0 or 0xD0 <= code <= 0xD7:
                    offset += 1
                    continue
                offset = start
                break
    raise ValueError("Missing JPEG end")


def _boxes(data: bytes, start: int, end: int) -> Iterator[tuple[bytes, int, int]]:
    count = 0
    while start < end:
        if end - start < 8 or count >= 10_000:
            raise ValueError("Invalid HEIF box")
        size = _UINT.unpack_from(data, start)[0]
        kind = data[start + 4 : start + 8]
        header = 8
        if size == 1:
            if end - start < 16:
                raise ValueError("Invalid HEIF box size")
            size = int.from_bytes(data[start + 8 : start + 16], "big")
            header = 16
        elif size == 0:
            size = end - start
        if size < header or size > end - start:
            raise ValueError("Invalid HEIF box size")
        yield kind, start + header, start + size
        start += size
        count += 1


def _heif_properties(data: bytes) -> bool:
    boxes = list(_boxes(data, 0, len(data)))
    if not boxes or boxes[0][0] != b"ftyp":
        raise ValueError("Invalid HEIF")
    _, start, end = boxes[0]
    if end - start < 8 or (end - start) % 4:
        raise ValueError("Invalid HEIF brands")
    major = data[start : start + 4]
    brands = {major, *(data[i : i + 4] for i in range(start + 8, end, 4))}
    if major not in _HEIF_BRANDS or brands & _SEQUENCE_BRANDS:
        raise ValueError("Unsupported HEIF brand")
    if any(kind in {b"moov", b"moof"} for kind, _, _ in boxes):
        raise ValueError("HEIF sequence")
    metadata = [(a, b) for kind, a, b in boxes if kind == b"meta"]
    if len(metadata) != 1:
        raise ValueError("Invalid HEIF metadata")
    start, end = metadata[0]
    if end - start < 4:
        raise ValueError("Invalid HEIF metadata")
    properties = set()
    for kind, a, b in _boxes(data, start + 4, end):
        if kind == b"iprp":
            for child, c, d in _boxes(data, a, b):
                if child == b"ipco":
                    properties.update(prop for prop, _, _ in _boxes(data, c, d))
    # A generic HEIF brand can also carry AV1. Check the actual codec configuration.
    if b"hvcC" not in properties or b"av1C" in properties:
        raise ValueError("Unsupported HEIF codec")
    return bool(properties & {b"irot", b"imir"})


def _limit_worker() -> None:
    # Wall time is enforced by the parent even where resource limits are unavailable.
    try:
        import resource
    except ImportError:
        return
    limits = [
        (resource.RLIMIT_CORE, 0),
        (resource.RLIMIT_CPU, _TIMEOUT),
        (resource.RLIMIT_FSIZE, _MAX_OUTPUT),
    ]
    if hasattr(resource, "RLIMIT_AS"):
        limits.append((resource.RLIMIT_AS, 1024 * 1024 * 1024))
    for kind, requested in limits:
        try:
            _, hard = resource.getrlimit(kind)
            ceiling = requested if hard == resource.RLIM_INFINITY else min(requested, hard)
            resource.setrlimit(kind, (ceiling, ceiling))
        except OSError, ValueError:
            continue


def _encode(image, format_name: str, limit: int, **options) -> bytes:
    with _BoundedBuffer(limit) as output:
        image.save(output, format=format_name, **options)
        return output.getvalue()


def _opaque(image):
    from PIL import Image

    if image.mode in {"RGBA", "LA", "PA"} or "transparency" in image.info:
        rgba = image.convert("RGBA")
        background = Image.new("RGB", image.size, "white")
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    if image.mode.startswith("I;16"):
        return image.point(lambda value: value / 257).convert("L").convert("RGB")
    return image.convert("RGB")


def _oriented(image, heif_transformed: bool | None):
    from PIL import Image, ImageOps

    if heif_transformed is None:
        return ImageOps.exif_transpose(image)
    # libheif already applies container transforms. Some files have EXIF orientation only.
    orientation = image.info.get("original_orientation")
    method = {
        2: Image.Transpose.FLIP_LEFT_RIGHT,
        3: Image.Transpose.ROTATE_180,
        4: Image.Transpose.FLIP_TOP_BOTTOM,
        5: Image.Transpose.TRANSPOSE,
        6: Image.Transpose.ROTATE_270,
        7: Image.Transpose.TRANSVERSE,
        8: Image.Transpose.ROTATE_90,
    }.get(orientation)
    return image.transpose(method) if method is not None and not heif_transformed else image.copy()


def _heif_jpeg(image) -> bytes:
    from PIL import Image

    current = _opaque(image)
    current.info.clear()
    for _ in range(24):
        for quality in (95, 90, 85):
            try:
                return _encode(current, "JPEG", _MAX_FILE, quality=quality, subsampling=0)
            except _OutputTooLarge:
                continue
        width, height = current.size
        if max(width, height) <= 1:
            break
        current = current.resize(
            (max(1, width * 4 // 5), max(1, height * 4 // 5)), Image.Resampling.LANCZOS
        )
    raise _OutputTooLarge()


def _process_image(data: bytes, mime: str, strip_metadata: bool) -> tuple[bytes, bytes]:
    import warnings

    from PIL import Image

    if not data or len(data) > _MAX_FILE or mime not in _MIMES:
        raise ValueError("Invalid image input")
    warnings.simplefilter("error", Image.DecompressionBombWarning)
    heif_transformed = None
    if mime == "image/jpeg":
        _jpeg_dimensions(data)
        format_name = "JPEG"
    elif mime == "image/png":
        _png_dimensions(data)
        # Pillow verifies PNG chunk checksums without decoding the image.
        with Image.open(BytesIO(data), formats=["PNG"]) as check:
            check.verify()
        format_name = "PNG"
    else:
        import pillow_heif

        heif_transformed = _heif_properties(data)
        pillow_heif.register_heif_opener()
        format_name = "HEIF"

    with Image.open(BytesIO(data), formats=[format_name]) as source:
        _dimensions(*source.size)
        if source.format != format_name or getattr(source, "n_frames", 1) != 1:
            raise ValueError("Multi-image input")
        source.load()
        _dimensions(*source.size)
        oriented = _oriented(source, heif_transformed)
        if format_name == "HEIF":
            original = _heif_jpeg(oriented)
        elif strip_metadata:
            if format_name == "JPEG":
                clean = _opaque(oriented)
                clean.info.clear()
                original = _encode(clean, "JPEG", _MAX_FILE, quality=95, subsampling=0)
            else:
                if "transparency" in oriented.info or oriented.mode == "PA":
                    clean = oriented.convert("RGBA")
                elif oriented.mode == "P":
                    clean = oriented.convert("RGB")
                else:
                    clean = oriented.copy()
                clean.info.clear()
                original = _encode(clean, "PNG", _MAX_FILE)
        else:
            original = data

    # Decode the exact XML content for the visible page, including any conversion losses.
    with Image.open(BytesIO(original), formats=["JPEG", "PNG"]) as converted:
        visible = _oriented(converted, None)
        visible.thumbnail((_MAX_EDGE, _MAX_EDGE), Image.Resampling.LANCZOS)
        opaque = _opaque(visible)
        opaque.info.clear()
        if format_name == "PNG":
            preview = _encode(opaque, "PNG", _MAX_PREVIEW)
        else:
            preview = _encode(opaque, "JPEG", _MAX_PREVIEW, quality=90, subsampling=0)
    return original, preview


def _worker() -> int:
    try:
        _limit_worker()
        mime, strip = sys.argv[1:]
        if strip not in {"0", "1"}:
            return 1
        data = sys.stdin.buffer.read(_MAX_FILE + 1)
        original, preview = _process_image(data, mime, strip == "1")
        output = sys.stdout.buffer
        output.write(_MAGIC + _UINT.pack(len(original)) + _UINT.pack(len(preview)))
        output.write(original)
        output.write(preview)
        return 0
    except Exception:
        # Decoder errors can contain source metadata.
        return 1


def _read_result(output: BinaryIO, mime: str) -> tuple[bytes, bytes]:
    output.seek(0, os.SEEK_END)
    size = output.tell()
    if size > _MAX_OUTPUT:
        raise ValueError("Image output limit exceeded")
    output.seek(0)
    if output.read(4) != _MAGIC:
        raise ValueError("Invalid image output")
    original_size = _UINT.unpack(output.read(4))[0]
    preview_size = _UINT.unpack(output.read(4))[0]
    if not 0 < original_size <= _MAX_FILE or not 0 < preview_size <= _MAX_PREVIEW:
        raise ValueError("Invalid image output size")
    if size != 12 + original_size + preview_size:
        raise ValueError("Invalid image output length")
    original = output.read(original_size)
    preview = output.read(preview_size)
    if mime == "image/png":
        _png_dimensions(original)
        dimensions = _png_dimensions(preview)
    else:
        _jpeg_dimensions(original)
        dimensions = _jpeg_dimensions(preview)
    if max(dimensions) > _MAX_EDGE:
        raise ValueError("Invalid preview dimensions")
    return original, preview


def prepare_image(data: bytes, mime: str, strip_metadata: bool) -> tuple[bytes, bytes]:
    """Return XML content and a bounded visible raster for a static image."""
    from invoices.contracts import AttachmentError

    if not data or len(data) > _MAX_FILE or mime not in _MIMES:
        raise AttachmentError()
    command = [sys.executable, "-I", str(Path(__file__).resolve()), mime, str(int(strip_metadata))]
    try:
        with _WORKERS, tempfile.TemporaryFile() as output:
            process = subprocess.run(
                command,
                input=data,
                stdout=output,
                stderr=subprocess.DEVNULL,
                env={"PATH": os.defpath},
                timeout=_TIMEOUT,
                check=False,
            )
            if process.returncode:
                raise ValueError("Image processing failed")
            return _read_result(output, mime)
    except OSError, ValueError, struct.error, subprocess.SubprocessError:
        raise AttachmentError() from None


if __name__ == "__main__":
    sys.exit(_worker())
