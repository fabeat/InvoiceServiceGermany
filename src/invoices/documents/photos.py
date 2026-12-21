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

from invoices.contracts import MAX_ATTACHMENT_BYTES as _MAX_FILE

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
    if end - start < 4 or data[start : start + 4] != bytes(4):
        raise ValueError("Invalid HEIF metadata")
    children = list(_boxes(data, start + 4, end))
    primary_boxes = [(a, b) for kind, a, b in children if kind == b"pitm"]
    property_boxes = [(a, b) for kind, a, b in children if kind == b"iprp"]
    if len(primary_boxes) != 1 or len(property_boxes) != 1:
        raise ValueError("Invalid HEIF item metadata")
    start, end = primary_boxes[0]
    if end - start < 4 or data[start + 1 : start + 4] != bytes(3):
        raise ValueError("Invalid HEIF primary item")
    version = data[start]
    if version not in (0, 1):
        raise ValueError("Invalid HEIF primary item version")
    id_size = 2 if version == 0 else 4
    if end - start != 4 + id_size:
        raise ValueError("Invalid HEIF primary item size")
    primary = int.from_bytes(data[start + 4 : end], "big")
    if not primary:
        raise ValueError("Invalid HEIF primary item ID")

    start, end = property_boxes[0]
    children = list(_boxes(data, start, end))
    containers = [(a, b) for kind, a, b in children if kind == b"ipco"]
    associations = [(a, b) for kind, a, b in children if kind == b"ipma"]
    if len(containers) != 1 or not associations:
        raise ValueError("Invalid HEIF item properties")
    properties = list(_boxes(data, *containers[0]))
    kinds = {kind for kind, _, _ in properties}
    # A generic HEIF brand can also carry AV1. Check the actual codec configuration.
    if b"hvcC" not in kinds or b"av1C" in kinds:
        raise ValueError("Unsupported HEIF codec")
    transformed = False
    for start, end in associations:
        # Validate all associations, including those belonging to other items.
        transformed |= _heif_associations(data, start, end, primary, properties)
    return transformed


def _heif_associations(
    data: bytes, start: int, end: int, primary: int, properties: list[tuple[bytes, int, int]]
) -> bool:
    if end - start < 8:
        raise ValueError("Invalid HEIF property associations")
    version = data[start]
    flags = int.from_bytes(data[start + 1 : start + 4], "big")
    if version not in (0, 1) or flags & ~1:
        raise ValueError("Invalid HEIF property association format")
    id_size = 2 if version == 0 else 4
    index_size = 2 if flags & 1 else 1
    index_mask = 0x7FFF if index_size == 2 else 0x7F
    count = int.from_bytes(data[start + 4 : start + 8], "big")
    offset = start + 8
    if count > (end - offset) // (id_size + 1):
        raise ValueError("Invalid HEIF property association count")
    transformed = False
    seen = set()
    for _ in range(count):
        if end - offset < id_size + 1:
            raise ValueError("Invalid HEIF property association item")
        item = int.from_bytes(data[offset : offset + id_size], "big")
        offset += id_size
        if not item or item in seen:
            raise ValueError("Invalid HEIF property association item ID")
        seen.add(item)
        associations = data[offset]
        offset += 1
        if associations > (end - offset) // index_size:
            raise ValueError("Invalid HEIF property association indices")
        for _ in range(associations):
            index = int.from_bytes(data[offset : offset + index_size], "big") & index_mask
            offset += index_size
            if index > len(properties):
                raise ValueError("Invalid HEIF property index")
            # Index zero denotes no association, even when the essential bit is set.
            if not index or item != primary:
                continue
            kind, a, b = properties[index - 1]
            if kind in {b"irot", b"imir"}:
                if b - a != 1 or data[a] & (0xFC if kind == b"irot" else 0xFE):
                    raise ValueError("Invalid HEIF image transformation")
                transformed |= kind == b"imir" or bool(data[a] & 3)
    if offset != end:
        raise ValueError("Invalid HEIF property association size")
    return transformed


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


def _png_color_source(image, data: bytes):
    """Keep 16-bit transparency comparisons ahead of Pillow's 8-bit conversion."""
    from PIL import Image

    if data[24:25] != b"\x10":
        return image
    color_type = data[25]
    if color_type == 0:
        # Pillow's conversion to L clips 16-bit values instead of scaling them.
        values = image.convert("I")
        gray = values.point([round(value / 257) for value in range(65536)], "L")
        transparent = image.info.get("transparency")
        if transparent is not None:
            alpha = values.point(
                [0 if value == transparent else 255 for value in range(65536)], "L"
            )
            gray = Image.merge("LA", (gray, alpha))
        gray.info = image.info.copy()
        gray.info.pop("transparency", None)
        return gray
    if color_type == 2 and "transparency" in image.info:
        import png

        # Pillow exposes only the high byte of RGB16, so distinct tRNS keys can
        # otherwise become indistinguishable. PyPNG applies tRNS at source depth.
        width, height, rows, _ = png.Reader(bytes=data).asRGBA8()
        with BytesIO() as pixels:
            for row in rows:
                pixels.write(bytes(row))
            rgba = Image.frombytes("RGBA", (width, height), pixels.getvalue())
        rgba.info = image.info.copy()
        rgba.info.pop("transparency", None)
        return rgba
    return image


def _to_srgb(image):
    """Convert embedded ICC colors to sRGB while keeping alpha independent."""
    from PIL import ImageCms

    alpha = None
    if image.mode in {"RGBA", "LA", "PA"} or "transparency" in image.info:
        alpha = image.convert("RGBA").getchannel("A")
    if image.mode == "LA":
        color = image.getchannel("L")
    elif image.mode in {"L", "RGB", "CMYK"}:
        color = image
    else:
        color = image.convert("RGB")
    if "icc_profile" in image.info:
        profile = image.info["icc_profile"]
        if not isinstance(profile, bytes) or not 0 < len(profile) <= _MAX_FILE:
            raise ValueError("Invalid image color profile")
        source_profile = ImageCms.ImageCmsProfile(BytesIO(profile))
        color = ImageCms.profileToProfile(
            color, source_profile, ImageCms.createProfile("sRGB"), outputMode="RGB"
        )
        if color is None:
            raise ValueError("Image color conversion failed")
    else:
        color = color.convert("RGB")
    if alpha is not None:
        color.putalpha(alpha)
    color.info.clear()
    return color


def _opaque(image):
    from PIL import Image

    if image.mode in {"RGBA", "LA", "PA"} or "transparency" in image.info:
        rgba = image.convert("RGBA")
        background = Image.new("RGB", image.size, "white")
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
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
        color_source = _png_color_source(source, data) if format_name == "PNG" else source
        oriented = _oriented(color_source, heif_transformed)
        normalized = _to_srgb(oriented)
        if format_name == "HEIF":
            original = _heif_jpeg(normalized)
        elif strip_metadata:
            if format_name == "JPEG":
                clean = _opaque(normalized)
                clean.info.clear()
                original = _encode(clean, "JPEG", _MAX_FILE, quality=95, subsampling=0)
            else:
                if (
                    source.mode.startswith("I;16")
                    and "transparency" not in source.info
                    and "icc_profile" not in source.info
                ):
                    # Preserve unprofiled 16-bit grayscale when no mask is needed.
                    clean = _oriented(source, None)
                else:
                    clean = normalized.copy()
                clean.info.clear()
                original = _encode(clean, "PNG", _MAX_FILE)
        else:
            original = data

    if not strip_metadata and format_name != "HEIF":
        visible = normalized
    else:
        # Decode the exact XML content for the visible page, including JPEG losses.
        with Image.open(BytesIO(original), formats=["JPEG", "PNG"]) as converted:
            converted.load()
            color_source = (
                _png_color_source(converted, original) if converted.format == "PNG" else converted
            )
            visible = _to_srgb(_oriented(color_source, None))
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
                env={"PATH": os.defpath, "MAX_ATTACHMENT_MIB": str(_MAX_FILE // (1024 * 1024))},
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
