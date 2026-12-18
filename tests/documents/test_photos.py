import struct
import subprocess
from io import BytesIO
from types import SimpleNamespace

import pillow_heif
import pytest
from PIL import Image, ImageOps, PngImagePlugin

from invoices.contracts import AttachmentError
from invoices.documents import photos


def bild(format_name="PNG", size=(64, 40), *, orientation=None, transparent=False):
    image = Image.new(
        "RGBA" if transparent else "RGB", size, (255, 0, 0, 0) if transparent else "red"
    )
    image.paste((0, 0, 255, 128) if transparent else "blue", (size[0] // 2, 0, *size))
    options = {}
    if orientation:
        exif = Image.Exif()
        exif[274] = orientation
        exif[270] = "Synthetische Beschreibung"
        options["exif"] = exif
    if format_name == "PNG":
        metadata = PngImagePlugin.PngInfo()
        metadata.add_text("Kommentar", "Synthetischer Inhalt")
        options["pnginfo"] = metadata
    output = BytesIO()
    image.save(output, format_name, **options)
    return output.getvalue()


def heic(*, multiple=False):
    source = Image.new("RGB", (32, 24), "red")
    container = pillow_heif.from_pillow(source)
    if multiple:
        container.add_from_pillow(Image.new("RGB", (32, 24), "blue"))
    output = BytesIO()
    container.save(output, quality=95)
    return output.getvalue()


def oeffnen(data):
    image = Image.open(BytesIO(data))
    image.load()
    return image


def rahmen(original, preview):
    return b"IMG1" + struct.pack(">II", len(original), len(preview)) + original + preview


@pytest.mark.parametrize(("format_name", "mime"), [("JPEG", "image/jpeg"), ("PNG", "image/png")])
@pytest.mark.parametrize("bereinigen", [False, True])
def test_original_ausrichtung_und_metadaten(format_name, mime, bereinigen):
    data = bild(format_name, orientation=6)
    original, preview = photos.prepare_image(data, mime, bereinigen)
    quelle = oeffnen(original)
    sichtbar = oeffnen(preview)
    assert sichtbar.size == (40, 64)
    assert sichtbar.format == format_name
    assert not sichtbar.getexif()
    if bereinigen:
        assert original != data
        assert quelle.size == (40, 64)
        assert not quelle.getexif()
        assert "Kommentar" not in quelle.info
        assert "icc_profile" not in quelle.info
    else:
        assert original == data
        assert quelle.getexif()[274] == 6
        assert ImageOps.exif_transpose(quelle).size == sichtbar.size


def test_transparenz_wird_auf_weiss_gesetzt():
    original, preview = photos.prepare_image(bild(transparent=True), "image/png", True)
    assert oeffnen(original).mode == "RGBA"
    sichtbar = oeffnen(preview)
    assert sichtbar.getpixel((1, 1)) == (255, 255, 255)
    assert sichtbar.getpixel((60, 1)) == (127, 127, 255)


def test_vorschau_wird_verkleinert():
    original, preview = photos.prepare_image(bild(size=(2200, 1100)), "image/png", False)
    assert oeffnen(original).size == (2200, 1100)
    assert oeffnen(preview).size == (1800, 900)


@pytest.mark.parametrize("mime", ["image/heic", "image/heif"])
@pytest.mark.parametrize("bereinigen", [False, True])
def test_echtes_heic_wird_immer_als_jpeg_ausgegeben(mime, bereinigen):
    original, preview = photos.prepare_image(heic(), mime, bereinigen)
    quelle, sichtbar = oeffnen(original), oeffnen(preview)
    assert quelle.format == sichtbar.format == "JPEG"
    assert quelle.size == sichtbar.size == (32, 24)
    assert not quelle.getexif()
    assert not sichtbar.getexif()
    pixel = quelle.getpixel((10, 10))
    assert isinstance(pixel, tuple) and pixel[0] > 220


def test_generische_heif_marke():
    data = heic()
    data = data[:8] + b"mif1" + data[12:]
    assert oeffnen(photos.prepare_image(data, "image/heif", False)[0]).format == "JPEG"


def test_mehrfachbilder_und_animation_werden_abgelehnt():
    output = BytesIO()
    Image.new("RGB", (8, 8), "red").save(
        output, "PNG", save_all=True, append_images=[Image.new("RGB", (8, 8), "blue")]
    )
    for data, mime in [
        (output.getvalue(), "image/png"),
        (heic(multiple=True), "image/heic"),
        (bild("JPEG") + bild("JPEG"), "image/jpeg"),
        (bild() + bild(), "image/png"),
    ]:
        with pytest.raises(AttachmentError):
            photos.prepare_image(data, mime, False)


@pytest.mark.parametrize(
    ("data", "mime"),
    [
        (b"", "image/png"),
        (b"x" * (5 * 1024 * 1024 + 1), "image/jpeg"),
        (bild(), "image/gif"),
        (bild(), "image/jpeg"),
        (bild("JPEG"), "image/png"),
        (b"not an image", "image/heic"),
        (bild()[:-5], "image/png"),
        (bild("JPEG")[:-3], "image/jpeg"),
    ],
)
def test_ungueltige_dateien_werden_ohne_inhalte_gemeldet(data, mime):
    with pytest.raises(AttachmentError) as error:
        photos.prepare_image(data, mime, False)
    assert str(error.value) == ""


def test_avif_und_sequenzmarken_werden_abgelehnt():
    data = heic()
    for marke in (b"avif", b"avis", b"msf1", b"hevx"):
        with pytest.raises(ValueError):
            photos._heif_properties(data[:8] + marke + data[12:])
    with pytest.raises(ValueError):
        photos._heif_properties(data.replace(b"hvcC", b"av1C"))


def test_bildgrenzen_und_beschaedigte_strukturen():
    png = bild()
    for width, height in ((0, 1), (16385, 1), (8000, 7000)):
        data = png[:16] + struct.pack(">II", width, height) + png[24:]
        with pytest.raises(ValueError):
            photos._png_dimensions(data)
    for data in (b"", png[:-1], png[:8] + b"\xff\xff\xff\xff" + png[12:]):
        with pytest.raises(ValueError):
            photos._png_dimensions(data)
    jpeg = bild("JPEG")
    for data in (
        b"",
        jpeg[:-1],
        jpeg[:2] + b"\xff\xe2\x00\x06MPF\x00" + jpeg[2:],
        jpeg[:2] + b"\xff\xd8" + jpeg[2:],
        jpeg[:2] + b"\xff\xe1\x00\x01" + jpeg[2:],
    ):
        with pytest.raises(ValueError):
            photos._jpeg_dimensions(data)


def test_progressives_jpeg():
    output = BytesIO()
    Image.new("RGB", (17, 13), "red").save(output, "JPEG", progressive=True)
    data = output.getvalue()
    assert photos._jpeg_dimensions(data) == (17, 13)
    assert oeffnen(photos.prepare_image(data, "image/jpeg", False)[1]).size == (17, 13)


def test_png_pruefsumme_wird_geprueft():
    data = bytearray(bild())
    data[29] ^= 1
    with pytest.raises(AttachmentError):
        photos.prepare_image(bytes(data), "image/png", False)


def test_png_palette_und_graustufen():
    for mode in ("P", "L", "I;16"):
        image = Image.new(mode, (12, 8), 128)
        output = BytesIO()
        image.save(output, "PNG")
        original, preview = photos._process_image(output.getvalue(), "image/png", True)
        assert oeffnen(original).size == (12, 8)
        assert oeffnen(preview).mode == "RGB"


@pytest.mark.parametrize("orientation", range(1, 9))
def test_heif_exif_ohne_containertransformation(orientation):
    image = Image.new("RGB", (12, 8), "red")
    image.info["original_orientation"] = orientation
    result = photos._oriented(image, False)
    assert result.size == ((8, 12) if orientation >= 5 else (12, 8))
    assert photos._oriented(image, True).size == (12, 8)


def test_heif_jpeg_wird_bei_ueberschreitung_verkleinert(monkeypatch):
    sizes = []

    def kodieren(image, format_name, limit, **options):
        sizes.append((image.size, options["quality"]))
        if image.width > 8:
            raise photos._OutputTooLarge()
        return b"synthetisch"

    monkeypatch.setattr(photos, "_encode", kodieren)
    assert photos._heif_jpeg(Image.new("RGB", (10, 8))) == b"synthetisch"
    assert sizes == [((10, 8), 95), ((10, 8), 90), ((10, 8), 85), ((8, 6), 95)]


def test_ausgabelimit_wird_durchgesetzt():
    with pytest.raises(photos._OutputTooLarge):
        photos._encode(Image.new("RGB", (10, 10)), "PNG", 8)
    with pytest.raises(photos._OutputTooLarge):
        photos._BoundedBuffer(0).write(b"x")


def test_ausgabeprotokoll():
    original, preview = photos._process_image(bild(), "image/png", False)
    framed = rahmen(original, preview)
    assert photos._read_result(BytesIO(framed), "image/png") == (original, preview)
    for invalid in (
        b"BAD!",
        b"IMG1",
        b"IMG1" + struct.pack(">II", 0, 1) + b"x",
        framed[:-1],
        rahmen(b"ungueltig", preview),
        rahmen(original, bild(size=(1801, 1))),
    ):
        with pytest.raises((ValueError, struct.error)):
            photos._read_result(BytesIO(invalid), "image/png")


@pytest.mark.parametrize("fehler", ["timeout", "start", "exit", "protokoll"])
def test_prozessfehler_werden_vereinheitlicht(monkeypatch, fehler):
    def ausfuehren(command, **kwargs):
        assert command[1] == "-I"
        assert kwargs["stderr"] == subprocess.DEVNULL
        assert kwargs["timeout"] > 0
        if fehler == "timeout":
            raise subprocess.TimeoutExpired(command, kwargs["timeout"])
        if fehler == "start":
            raise OSError("synthetisch")
        return SimpleNamespace(returncode=1 if fehler == "exit" else 0)

    monkeypatch.setattr(photos.subprocess, "run", ausfuehren)
    with pytest.raises(AttachmentError) as error:
        photos.prepare_image(bild(), "image/png", False)
    assert str(error.value) == ""


def test_worker_protokoll(monkeypatch):
    data = bild()
    output = BytesIO()
    monkeypatch.setattr(photos, "_limit_worker", lambda: None)
    monkeypatch.setattr(photos.sys, "argv", ["photos.py", "image/png", "0"])
    monkeypatch.setattr(photos.sys, "stdin", SimpleNamespace(buffer=BytesIO(data)))
    monkeypatch.setattr(photos.sys, "stdout", SimpleNamespace(buffer=output))
    assert photos._worker() == 0
    assert photos._read_result(output, "image/png")[0] == data
    monkeypatch.setattr(photos.sys, "argv", ["photos.py", "image/png", "x"])
    assert photos._worker() == 1
    monkeypatch.setattr(photos.sys, "argv", ["photos.py", "image/png", "0"])
    monkeypatch.setattr(photos.sys, "stdin", SimpleNamespace(buffer=BytesIO(b"ungueltig")))
    assert photos._worker() == 1


def box(typ, payload=b""):
    return struct.pack(">I", 8 + len(payload)) + typ + payload


def test_heif_boxgrenzen_und_metadaten():
    assert list(photos._boxes(struct.pack(">I4sQ", 1, b"test", 16), 0, 16)) == [(b"test", 16, 16)]
    assert list(photos._boxes(b"\x00\x00\x00\x00test", 0, 8)) == [(b"test", 8, 8)]
    for data in (
        b"x",
        struct.pack(">I4s", 1, b"test"),
        struct.pack(">I4s", 7, b"test"),
        struct.pack(">I4s", 9, b"test"),
    ):
        with pytest.raises(ValueError):
            list(photos._boxes(data, 0, len(data)))

    ftyp = box(b"ftyp", b"heic\x00\x00\x00\x00mif1")
    codec = box(b"ipco", box(b"hvcC") + box(b"irot", b"\x01"))
    meta = box(b"meta", bytes(4) + box(b"iprp", codec))
    assert photos._heif_properties(ftyp + meta)
    for data in (
        b"",
        box(b"ftyp", b"heic"),
        box(b"ftyp", b"heic12345"),
        ftyp + box(b"moov") + meta,
        ftyp,
        ftyp + box(b"meta", b"123"),
        ftyp + box(b"meta", bytes(4)),
        ftyp + meta + meta,
    ):
        with pytest.raises(ValueError):
            photos._heif_properties(data)


def test_beschaedigte_jpeg_marker_werden_abgelehnt():
    for data in (
        b"\xff\xd8x",
        b"\xff\xd8\xff",
        b"\xff\xd8\xff\xd9",
        b"\xff\xd8\xff\xe1",
        b"\xff\xd8\xff\xc0\x00\x02",
        b"\xff\xd8\xff\xda\x00\x02abc",
        b"\xff\xd8\xff\xda\x00\x02abc\xff",
        b"\xff\xd8\xff\xda\x00\x02abc\xff\x00",
    ):
        with pytest.raises(ValueError):
            photos._jpeg_dimensions(data)


def test_png_endmarke_und_chunkgrenze():
    png = bild()
    for data in (
        png + b"x",
        png[:8] + struct.pack(">I", 0) + b"acTL" + bytes(4) + png[8:],
        png[:8] + (struct.pack(">I", 0) + b"tEXt" + bytes(4)) * 10_000 + png[8:],
    ):
        with pytest.raises(ValueError):
            photos._png_dimensions(data)


def test_heif_kann_mit_einer_seite_nicht_weiter_verkleinert_werden(monkeypatch):
    def zu_gross(*args, **kwargs):
        raise photos._OutputTooLarge()

    monkeypatch.setattr(photos, "_encode", zu_gross)
    with pytest.raises(photos._OutputTooLarge):
        photos._heif_jpeg(Image.new("RGB", (1, 1)))


def test_worker_ressourcengrenzen(monkeypatch):
    import resource

    calls = []

    def grenzen(kind):
        if kind == resource.RLIMIT_CPU:
            raise OSError()
        return (0, resource.RLIM_INFINITY if kind == resource.RLIMIT_CORE else 1024)

    def setzen(kind, limits):
        calls.append((kind, limits))

    monkeypatch.setattr(resource, "getrlimit", grenzen)
    monkeypatch.setattr(resource, "setrlimit", setzen)
    photos._limit_worker()
    assert (resource.RLIMIT_CORE, (0, 0)) in calls
    assert (resource.RLIMIT_FSIZE, (1024, 1024)) in calls


def test_ausgabe_und_eingabegrenzen():
    with pytest.raises(ValueError):
        photos._process_image(b"", "image/png", False)
    with pytest.raises(ValueError):
        photos._read_result(BytesIO(bytes(photos._MAX_OUTPUT + 1)), "image/png")
    for original, preview in ((b"x", b""), (b"x", b"x")):
        with pytest.raises(ValueError):
            photos._read_result(BytesIO(rahmen(original, preview) + b"x"), "image/png")


def test_heic_containerorientierung_wird_nicht_doppelt_angewendet():
    pillow_heif.register_heif_opener()
    source = Image.new("RGB", (64, 40), "red")
    source.paste("blue", (32, 0, 64, 40))
    exif = Image.Exif()
    exif[274] = 6
    source.info["exif"] = exif.tobytes()
    output = BytesIO()
    pillow_heif.from_pillow(source).save(output, quality=95)
    data = output.getvalue()
    assert photos._heif_properties(data)
    decoded = oeffnen(data)
    original, preview = photos.prepare_image(data, "image/heic", False)
    result = oeffnen(original)
    assert result.size == decoded.size == oeffnen(preview).size
    assert not result.getexif()
    # The HEIF decoder has already applied the container's rotation.
    for position in ((5, 5), (decoded.width - 6, 5)):
        expected = decoded.getpixel(position)
        actual = result.getpixel(position)
        assert isinstance(expected, tuple) and isinstance(actual, tuple)
        assert max(abs(a - b) for a, b in zip(expected, actual, strict=True)) < 30


@pytest.mark.parametrize(
    ("data", "mime", "format_name"),
    [
        (bild("JPEG", orientation=6), "image/jpeg", "JPEG"),
        (bild("PNG", orientation=6), "image/png", "PNG"),
        (heic(), "image/heic", "JPEG"),
    ],
)
def test_direkte_bildverarbeitung_mit_bereinigung(data, mime, format_name):
    original, preview = photos._process_image(data, mime, True)
    quelle, sichtbar = oeffnen(original), oeffnen(preview)
    assert quelle.format == sichtbar.format == format_name
    assert quelle.size == sichtbar.size
    assert not quelle.getexif()
    assert not sichtbar.getexif()
