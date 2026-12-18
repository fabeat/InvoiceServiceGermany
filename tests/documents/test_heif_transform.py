"""Prüft die Zuordnung von HEIF-Transformationen zum Hauptbild."""

import struct
from io import BytesIO

import pillow_heif
import pytest
from PIL import Image, ImageOps

from invoices.documents import photos


def box(kind, payload=b""):
    return struct.pack(">I", 8 + len(payload)) + kind + payload


def vollbox(kind, version, flags, payload):
    return box(kind, bytes([version]) + flags.to_bytes(3, "big") + payload)


def zuordnungen(eintraege, *, version=0, breit=False):
    id_size = 2 if version == 0 else 4
    index_size = 2 if breit else 1
    payload = len(eintraege).to_bytes(4, "big")
    for item, indices in eintraege:
        payload += item.to_bytes(id_size, "big") + bytes([len(indices)])
        payload += b"".join(index.to_bytes(index_size, "big") for index in indices)
    return vollbox(b"ipma", version, int(breit), payload)


def datei(eigenschaften, zuordnung, *, hauptbild=1, version=0):
    id_size = 2 if version == 0 else 4
    pitm = vollbox(b"pitm", version, 0, hauptbild.to_bytes(id_size, "big"))
    iprp = box(b"iprp", box(b"ipco", b"".join(eigenschaften)) + zuordnung)
    return box(b"ftyp", b"heic" + bytes(4) + b"mif1") + vollbox(b"meta", 0, 0, pitm + iprp)


@pytest.mark.parametrize("breit", [False, True])
@pytest.mark.parametrize("version", [0, 1])
def test_nur_zugeordnete_transformation_des_hauptbildes(breit, version):
    hauptbild = 1 if version == 0 else 70_000
    essential = 0x8000 if breit else 0x80
    eigenschaften = [box(b"hvcC", b"x"), box(b"irot", b"\x03"), box(b"imir", b"\x01")]
    for indices, erwartet in (
        ([1], False),
        ([1, essential], False),
        ([1, essential | 2], True),
        ([1, 3], True),
    ):
        zuordnung = zuordnungen([(hauptbild, indices), (2, [2, 3])], version=version, breit=breit)
        assert (
            photos._heif_properties(
                datei(eigenschaften, zuordnung, hauptbild=hauptbild, version=version)
            )
            is erwartet
        )


def test_breiter_index_und_identische_drehung():
    eigenschaften = [box(b"hvcC", b"x")] + [box(b"free") for _ in range(129)]
    eigenschaften += [box(b"irot", b"\x03"), box(b"irot", b"\x00")]
    for index, erwartet in ((131, True), (132, False)):
        zuordnung = zuordnungen([(1, [0x8000 | index])], breit=True)
        assert photos._heif_properties(datei(eigenschaften, zuordnung)) is erwartet


def test_fremdes_echtes_bild_wird_nicht_als_hauptbild_gewertet():
    erstes = Image.new("RGB", (32, 24), "red")
    zweites = Image.new("RGB", (32, 24), "blue")
    exif = Image.Exif()
    exif[274] = 6
    zweites.info["exif"] = exif.tobytes()
    container = pillow_heif.from_pillow(erstes)
    container.add_from_pillow(zweites)
    output = BytesIO()
    container.save(output, quality=95)
    daten = output.getvalue()
    assert b"irot" in daten
    assert not photos._heif_properties(daten)


def synthetisches_bild():
    bild = Image.new("RGB", (32, 24), "red")
    bild.paste("blue", (16, 0, 32, 12))
    bild.paste("green", (0, 12, 16, 24))
    bild.paste("yellow", (16, 12, 32, 24))
    return bild


def echtes_heic_mit_exif(orientation):
    bild = synthetisches_bild()
    exif = Image.Exif()
    exif[274] = orientation
    # Keep the encoded pixels unrotated so EXIF and the container both describe the transformation.
    container = pillow_heif.from_bytes(bild.mode, bild.size, bild.tobytes())
    container[0].info["exif"] = exif.tobytes()
    output = BytesIO()
    container.save(output, quality=95)
    return output.getvalue()


def entferne_drehzuordnung(daten):
    daten = bytearray(daten)
    for kind, a, b in photos._boxes(bytes(daten), 0, len(daten)):
        if kind != b"meta":
            continue
        for kind, iprp_start, iprp_end in photos._boxes(bytes(daten), a + 4, b):
            if kind != b"iprp":
                continue
            kinder = list(photos._boxes(bytes(daten), iprp_start, iprp_end))
            _, c, d = next(k for k in kinder if k[0] == b"ipco")
            indices = {
                i
                for i, (k, _, _) in enumerate(photos._boxes(bytes(daten), c, d), 1)
                if k in {b"irot", b"imir"}
            }
            _, c, _ = next(k for k in kinder if k[0] == b"ipma")
            assert daten[c : c + 4] == bytes(4)
            assert int.from_bytes(daten[c + 4 : c + 8], "big") == 1
            anzahl = daten[c + 10]
            entfernt = 0
            for offset in range(c + 11, c + 11 + anzahl):
                if daten[offset] & 0x7F in indices:
                    daten[offset] = 0
                    entfernt += 1
            assert entfernt
            return bytes(daten)
    raise AssertionError("Drehzuordnung fehlt")


@pytest.mark.parametrize("orientation", range(2, 9))
def test_exif_ersetzt_fehlende_containertransformation_ohne_doppeldrehung(orientation):
    daten = echtes_heic_mit_exif(orientation)
    ohne_zuordnung = entferne_drehzuordnung(daten)
    assert photos._heif_properties(daten)
    assert not photos._heif_properties(ohne_zuordnung)
    erwartet = synthetisches_bild()
    exif = Image.Exif()
    exif[274] = orientation
    erwartet.info["exif"] = exif.tobytes()
    erwartet = ImageOps.exif_transpose(erwartet)
    for quelle in (daten, ohne_zuordnung):
        original, vorschau = photos.prepare_image(quelle, "image/heic", False)
        for ergebnis in (original, vorschau):
            with Image.open(BytesIO(ergebnis)) as bild:
                assert bild.size == erwartet.size
                for x, y in ((1, 1), (3, 1), (1, 3), (3, 3)):
                    punkt = (bild.width * x // 4, bild.height * y // 4)
                    ist, soll = bild.getpixel(punkt), erwartet.getpixel(punkt)
                    assert isinstance(ist, tuple) and isinstance(soll, tuple)
                    assert all(abs(a - b) < 60 for a, b in zip(ist, soll, strict=True))
                assert not bild.getexif()


@pytest.mark.parametrize(
    "zuordnung",
    [
        box(b"ipma", b""),
        vollbox(b"ipma", 2, 0, bytes(4)),
        vollbox(b"ipma", 0, 2, bytes(4)),
        vollbox(b"ipma", 0, 0, b"\xff\xff\xff\xff"),
        vollbox(b"ipma", 0, 0, b"\x00\x00\x00\x01\x00\x00\x00"),
        zuordnungen([(0, [1])]),
        zuordnungen([(1, [1]), (1, [1])]),
        zuordnungen([(1, [9])]),
        zuordnungen([(2, [9])]),
        vollbox(b"ipma", 0, 0, b"\x00\x00\x00\x01\x00\x01\x02\x01"),
        vollbox(b"ipma", 0, 0, bytes(4) + b"x"),
    ],
)
def test_ungueltige_zuordnungen(zuordnung):
    with pytest.raises(ValueError):
        photos._heif_properties(datei([box(b"hvcC", b"x")], zuordnung))


@pytest.mark.parametrize("wert", [b"", b"\x04", b"\x01\x02"])
def test_ungueltige_dreheigenschaft(wert):
    with pytest.raises(ValueError):
        photos._heif_properties(
            datei([box(b"hvcC", b"x"), box(b"irot", wert)], zuordnungen([(1, [2])]))
        )


def test_ungueltige_hauptbild_und_eigenschaftsboxen():
    ftyp = box(b"ftyp", b"heic" + bytes(4) + b"mif1")
    pitm = vollbox(b"pitm", 0, 0, b"\x00\x01")
    ipco = box(b"ipco", box(b"hvcC", b"x"))
    ipma = zuordnungen([(1, [1])])
    iprp = box(b"iprp", ipco + ipma)
    for kinder in (
        iprp,
        pitm,
        pitm + pitm + iprp,
        pitm + iprp + iprp,
        box(b"pitm", b"\x00\x00\x00") + iprp,
        vollbox(b"pitm", 0, 1, b"\x00\x01") + iprp,
        vollbox(b"pitm", 2, 0, b"\x00\x01") + iprp,
        vollbox(b"pitm", 1, 0, b"\x00\x01") + iprp,
        vollbox(b"pitm", 0, 0, bytes(2)) + iprp,
        pitm + box(b"iprp", ipma),
        pitm + box(b"iprp", ipco + ipco + ipma),
        pitm + box(b"iprp", ipco),
        pitm + box(b"iprp", box(b"ipco", box(b"av1C", b"x")) + ipma),
        pitm + box(b"iprp", box(b"ipco", box(b"hvcC") + box(b"av1C")) + ipma),
    ):
        with pytest.raises(ValueError):
            photos._heif_properties(ftyp + vollbox(b"meta", 0, 0, kinder))
    with pytest.raises(ValueError):
        photos._heif_properties(ftyp + vollbox(b"meta", 1, 0, pitm + iprp))


def test_zuordnung_mit_abgeschnittenem_letzten_eintrag():
    # The first entry consumes the bytes needed for the second entry.
    ipma = vollbox(b"ipma", 0, 0, b"\x00\x00\x00\x02\x00\x01\x03\x01\x01\x01")
    with pytest.raises(ValueError):
        photos._heif_properties(datei([box(b"hvcC", b"x")], ipma))


def test_mehrere_zuordnungsboxen_werden_geprueft():
    eigenschaften = [box(b"hvcC", b"x"), box(b"irot", b"\x03")]
    fremd = zuordnungen([(2, [2])])
    eigen = zuordnungen([(1, [1, 2])], breit=True)
    assert photos._heif_properties(datei(eigenschaften, fremd + eigen))
    ungueltig = zuordnungen([(2, [3])])
    with pytest.raises(ValueError):
        photos._heif_properties(datei(eigenschaften, eigen + ungueltig))
