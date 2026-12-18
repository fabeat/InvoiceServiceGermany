import struct
import zlib
from io import BytesIO

import pillow_heif
import png
import pytest
from PIL import Image, ImageCms

from invoices.contracts import AttachmentError
from invoices.documents import photos


def oeffnen(data):
    with Image.open(BytesIO(data)) as image:
        image.load()
        return image.copy()


def png16(werte, *, grau, transparent=None, interlaced=False):
    output = BytesIO()
    breite = len(werte) if grau else len(werte) // 3
    png.Writer(
        breite,
        1,
        greyscale=grau,
        bitdepth=16,
        transparent=transparent,
        interlace=interlaced,
    ).write(output, [werte])
    return output.getvalue()


def mit_exif(data, orientation):
    exif = Image.Exif()
    exif[274] = orientation
    payload = exif.tobytes()[6:]
    chunk = b"eXIf" + payload
    return (
        data[:33]
        + struct.pack(">I", len(payload))
        + chunk
        + struct.pack(">I", zlib.crc32(chunk))
        + data[33:]
    )


def lineares_profil():
    profile = bytearray(ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes())
    anzahl = struct.unpack_from(">I", profile, 128)[0]
    for index in range(anzahl):
        name, offset, _ = struct.unpack_from(">4sII", profile, 132 + 12 * index)
        if name in {b"rTRC", b"gTRC", b"bTRC"}:
            profile[offset : offset + 16] = b"para" + bytes(4) + struct.pack(">HHI", 0, 0, 65536)
    return bytes(profile)


@pytest.mark.parametrize("bereinigen", [False, True])
@pytest.mark.parametrize("interlaced", [False, True])
def test_graustufen16_mit_transparenz_und_ausrichtung(bereinigen, interlaced):
    data = mit_exif(
        png16([0, 16384, 32768, 65535], grau=True, transparent=32768, interlaced=interlaced), 6
    )
    original, vorschau = photos._process_image(data, "image/png", bereinigen)
    if not bereinigen:
        assert original == data
    else:
        quelle = oeffnen(original)
        assert not quelle.getexif()
        assert quelle.getpixel((0, 2)) == (128, 128, 128, 0)
    sichtbar = oeffnen(vorschau)
    assert sichtbar.size == (1, 4)
    assert list(sichtbar.get_flattened_data()) == [
        (0, 0, 0),
        (64, 64, 64),
        (255, 255, 255),
        (255, 255, 255),
    ]


@pytest.mark.parametrize("bereinigen", [False, True])
@pytest.mark.parametrize("interlaced", [False, True])
def test_rgb16_transparenz_vergleicht_alle_bits(bereinigen, interlaced):
    key = (0x1234, 0x5678, 0x9ABC)
    data = png16([*key, 0x1235, 0x5678, 0x9ABC], grau=False, transparent=key, interlaced=interlaced)
    original, vorschau = photos._process_image(data, "image/png", bereinigen)
    if bereinigen:
        assert list(oeffnen(original).get_flattened_data()) == [
            (18, 86, 154, 0),
            (18, 86, 154, 255),
        ]
    else:
        assert original == data
    assert list(oeffnen(vorschau).get_flattened_data()) == [(255, 255, 255), (18, 86, 154)]


def profiliertes_bild(format_name, profile, *, alpha=False):
    image = Image.new(
        "RGBA" if alpha else "RGB", (20, 12), (64, 128, 192, 128) if alpha else (64, 128, 192)
    )
    output = BytesIO()
    if format_name == "HEIF":
        pillow_heif.from_pillow(image).save(output, quality=95, icc_profile=profile)
        pillow_heif.register_heif_opener()
    else:
        image.save(output, format_name, icc_profile=profile, quality=95, subsampling=0)
    return output.getvalue()


@pytest.mark.parametrize(
    ("format_name", "mime"), [("JPEG", "image/jpeg"), ("PNG", "image/png"), ("HEIF", "image/heic")]
)
@pytest.mark.parametrize("bereinigen", [False, True])
def test_farbprofil_wird_einmal_nach_srgb_umgerechnet(format_name, mime, bereinigen):
    profile = lineares_profil()
    data = profiliertes_bild(format_name, profile)
    quelle = oeffnen(data).convert("RGB")
    umgerechnet = ImageCms.profileToProfile(
        quelle,
        ImageCms.ImageCmsProfile(BytesIO(profile)),
        ImageCms.createProfile("sRGB"),
        outputMode="RGB",
    )
    assert umgerechnet is not None
    erwartet = umgerechnet.getpixel((5, 5))
    assert isinstance(erwartet, tuple) and erwartet[0] > 120
    original, vorschau = photos._process_image(data, mime, bereinigen)
    if format_name != "HEIF" and not bereinigen:
        assert original == data
    else:
        assert "icc_profile" not in oeffnen(original).info
        pixel = oeffnen(original).getpixel((5, 5))
        assert (
            isinstance(pixel, tuple)
            and max(abs(a - b) for a, b in zip(pixel, erwartet, strict=True)) <= 5
        )
    pixel = oeffnen(vorschau).getpixel((5, 5))
    assert (
        isinstance(pixel, tuple)
        and max(abs(a - b) for a, b in zip(pixel, erwartet, strict=True)) <= 5
    )


@pytest.mark.parametrize("bereinigen", [False, True])
def test_farbprofil_vor_transparenz_auf_weiss(bereinigen):
    data = profiliertes_bild("PNG", lineares_profil(), alpha=True)
    original, vorschau = photos._process_image(data, "image/png", bereinigen)
    if bereinigen:
        assert oeffnen(original).getpixel((5, 5)) == (137, 188, 225, 128)
    assert oeffnen(vorschau).getpixel((5, 5)) == (196, 221, 240)


@pytest.mark.parametrize(
    ("format_name", "mime"), [("JPEG", "image/jpeg"), ("PNG", "image/png"), ("HEIF", "image/heic")]
)
def test_ungueltiges_farbprofil_wird_abgewiesen(format_name, mime):
    data = profiliertes_bild(format_name, b"synthetic invalid profile")
    with pytest.raises(AttachmentError):
        photos.prepare_image(data, mime, False)


def test_graustufen16_ohne_transparenz_bleiben_im_original_hochaufgeloest():
    data = png16([0, 16384, 32768, 65535], grau=True)
    original, vorschau = photos._process_image(data, "image/png", True)
    assert list(oeffnen(original).get_flattened_data()) == [0, 16384, 32768, 65535]
    assert list(oeffnen(vorschau).get_flattened_data()) == [
        (0, 0, 0),
        (64, 64, 64),
        (128, 128, 128),
        (255, 255, 255),
    ]


def test_farbverarbeitung_im_isolierten_worker():
    data = png16(
        [0x1234, 0x5678, 0x9ABC, 0x1235, 0x5678, 0x9ABC],
        grau=False,
        transparent=(0x1234, 0x5678, 0x9ABC),
        interlaced=True,
    )
    original, vorschau = photos.prepare_image(data, "image/png", True)
    assert list(oeffnen(original).get_flattened_data())[1] == (18, 86, 154, 255)
    assert list(oeffnen(vorschau).get_flattened_data())[0] == (255, 255, 255)
    profiliert = profiliertes_bild("PNG", lineares_profil(), alpha=True)
    _, vorschau = photos.prepare_image(profiliert, "image/png", False)
    assert oeffnen(vorschau).getpixel((5, 5)) == (196, 221, 240)


def test_ungueltige_und_fehlende_profile_werden_sicher_behandelt():
    image = Image.new("RGB", (1, 1))
    for profile in (None, b"", b"invalid"):
        image.info["icc_profile"] = profile
        with pytest.raises((ValueError, OSError, ImageCms.PyCMSError)):
            photos._to_srgb(image)


def test_rgb16_ohne_transparenz_und_palette_mit_transparenz():
    data = png16([0, 16384, 65535], grau=False)
    original, vorschau = photos._process_image(data, "image/png", False)
    assert original == data
    assert oeffnen(vorschau).getpixel((0, 0)) == (0, 64, 255)
    image = Image.new("P", (1, 1))
    image.putpalette([255, 0, 0] + [0] * 765)
    image.info["transparency"] = 0
    output = BytesIO()
    image.save(output, "PNG")
    _, vorschau = photos._process_image(output.getvalue(), "image/png", True)
    assert oeffnen(vorschau).getpixel((0, 0)) == (255, 255, 255)
