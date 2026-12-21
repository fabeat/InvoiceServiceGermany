import struct
import subprocess
import sys
from io import BytesIO
from types import SimpleNamespace

import pytest
from PIL import Image
from pypdf import PdfWriter
from pypdf.generic import ArrayObject, DictionaryObject, NameObject, TextStringObject

from invoices.contracts import MAX_ATTACHMENT_BYTES, Attachment, AttachmentError
from invoices.documents import annex


def pdf(pages=1, *, mutation=None, encrypted=False, width=595, height=842):
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=width, height=height)
    if mutation:
        mutation(writer)
    if encrypted:
        writer.encrypt("synthetic-password")
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def attachment(data):
    return Attachment(id="a1", filename="test.pdf").with_content(data)


def dictionary(**values):
    return DictionaryObject({NameObject("/" + key): value for key, value in values.items()})


def action(writer):
    writer.root_object[NameObject("/OpenAction")] = dictionary(
        S=NameObject("/Launch"), F=TextStringObject("test")
    )


def associated_file(writer):
    writer.pages[0][NameObject("/AF")] = ArrayObject([dictionary(Type=NameObject("/Filespec"))])


def form(writer):
    writer.root_object[NameObject("/AcroForm")] = dictionary(Fields=ArrayObject())


def nested_action(writer):
    writer.root_object[NameObject("/Test")] = dictionary(
        Next=dictionary(S=NameObject("/JavaScript"), JS=TextStringObject("test"))
    )


def embedded(writer):
    writer.add_attachment("test.txt", b"synthetic")


def test_render_mehrerer_anlagen_und_seiten():
    result = annex.render_pages([attachment(pdf(2)), attachment(pdf(1, width=842, height=595))])
    assert [len(pages) for pages in result] == [2, 1]
    for pages in result:
        for page in pages:
            assert page.startswith(b"\x89PNG\r\n\x1a\n")
            width, height = struct.unpack(">II", page[16:24])
            assert max(width, height) <= 1800
            assert max(width, height) >= 1700


@pytest.mark.parametrize("mutation", [action, associated_file, form, nested_action, embedded])
def test_aktive_und_verschachtelte_inhalte_werden_abgelehnt(mutation):
    data = pdf(mutation=mutation)
    with pytest.raises(ValueError):
        annex._validate_pdf(data, 20)
    with pytest.raises(AttachmentError):
        annex.render_pages([attachment(data)])


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"not a pdf",
        b"%PDF-1.7\ntruncated",
        pdf(0),
        pdf(encrypted=True),
        pdf(21),
        pdf(width=20000),
    ],
)
def test_ungueltige_oder_zu_grosse_pdf_werden_abgelehnt(data):
    with pytest.raises(AttachmentError):
        annex.render_pages([attachment(data)])


def test_seitengrenze_ueber_alle_anlagen():
    with pytest.raises(AttachmentError):
        annex.render_pages([attachment(pdf(11)), attachment(pdf(10))])


def test_dateigrenze_und_leere_liste_ohne_prozess(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("Es darf kein Prozess gestartet werden")

    monkeypatch.setattr(annex.subprocess, "run", unexpected)
    assert annex.render_pages([]) == []
    with pytest.raises(AttachmentError):
        annex.render_pages([attachment(b"")])
    with pytest.raises(AttachmentError):
        annex.render_pages([attachment(b"x" * MAX_ATTACHMENT_BYTES), attachment(b"x")])


@pytest.mark.parametrize("failure", ["timeout", "exit", "broken", "launch"])
def test_prozessfehler_werden_vereinheitlicht(monkeypatch, failure):
    def run(command, **kwargs):
        assert command[1] == "-I"
        assert kwargs["stderr"] == subprocess.DEVNULL
        assert kwargs["timeout"] > 0
        if failure == "timeout":
            raise subprocess.TimeoutExpired(command, kwargs["timeout"])
        if failure == "launch":
            raise OSError("synthetic")
        if failure == "broken":
            kwargs["stdout"].write(b"ANN1")
        return SimpleNamespace(returncode=1 if failure == "exit" else 0)

    monkeypatch.setattr(annex.subprocess, "run", run)
    with pytest.raises(AttachmentError) as error:
        annex.render_pages([attachment(b"synthetic")])
    assert str(error.value) == ""


def test_abgelaufene_gesamtzeit(monkeypatch):
    values = iter([1.0, 100.0])
    monkeypatch.setattr(annex.time, "monotonic", lambda: next(values))
    with pytest.raises(AttachmentError):
        annex.render_pages([attachment(b"synthetic")])


def framed(page, count=1, suffix=b""):
    return b"ANN1" + struct.pack(">II", count, len(page)) + page + suffix


def png_header(width=1, height=1):
    return (
        b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", width, height)
    )


@pytest.mark.parametrize(
    "data,limit",
    [
        (b"BAD!", 20),
        (framed(png_header(), count=0), 20),
        (framed(png_header(), count=21), 20),
        (b"ANN1" + struct.pack(">II", 1, 100) + b"x", 20),
        (framed(b"x" * 24), 20),
        (framed(png_header(1801, 1)), 20),
        (framed(png_header(0, 1)), 20),
        (framed(png_header(), suffix=b"x"), 20),
    ],
)
def test_ungueltiges_rasterprotokoll(data, limit):
    with pytest.raises((ValueError, struct.error)):
        annex._read_pages(BytesIO(data), limit, 1024)


def test_rasterprotokoll_ausgabegrenze():
    with pytest.raises(ValueError):
        annex._read_pages(BytesIO(framed(png_header())), 20, 1)
    assert annex._read_pages(BytesIO(framed(png_header())), 20, 1024) == [png_header()]


@pytest.mark.parametrize("dimensions", [(0, 1), (-1, 1), (float("inf"), 1), (1, 14401)])
def test_ungueltige_seitenmasse(dimensions):
    with pytest.raises(ValueError):
        annex._page_scale(*dimensions)


def test_skalierung_begrenzt_die_laengste_kante():
    assert annex._page_scale(595, 842) == 150 / 72
    assert 1799 <= annex._page_scale(1000, 4000) * 4000 <= 1800


def test_worker_eingabe_und_fehler(monkeypatch):
    monkeypatch.setattr(annex, "_limit_worker", lambda: None)
    monkeypatch.setattr(sys, "argv", ["worker", "20", "100"])
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=BytesIO(b"")))
    assert annex._worker() == 1
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=BytesIO(b"x" * 101)))
    assert annex._worker() == 1
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=BytesIO(b"bad")))
    assert annex._worker() == 1
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=BytesIO(b"valid")))
    monkeypatch.setattr(annex, "_validate_pdf", lambda data, limit: 1)
    monkeypatch.setattr(annex, "_write_pages", lambda data, count, output: output.write(data))
    output = BytesIO()
    monkeypatch.setattr(sys, "stdout", SimpleNamespace(buffer=output))
    assert annex._worker() == 0
    assert output.getvalue() == b"valid"


def test_raster_writer_mit_synthetischem_renderer(monkeypatch):
    class Bitmap:
        def to_pil(self):
            return Image.new("RGB", (2, 3), "white")

        def close(self):
            pass

    class Page:
        def get_size(self):
            return (595, 842)

        def render(self, **kwargs):
            assert kwargs["may_draw_forms"] is False
            return Bitmap()

        def close(self):
            pass

    class Document:
        def __init__(self, data):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def __len__(self):
            return 1

        def __getitem__(self, index):
            return Page()

    monkeypatch.setitem(
        sys.modules, "pypdfium2", SimpleNamespace(PdfDocument=Document, PdfBitmap=Bitmap)
    )
    output = BytesIO()
    annex._write_pages(b"synthetic", 1, output)
    assert annex._read_pages(output, 20, 1024)[0].startswith(b"\x89PNG")
    with pytest.raises(ValueError):
        annex._write_pages(b"synthetic", 2, BytesIO())
    monkeypatch.setattr(annex, "_MAX_OUTPUT", 1)
    with pytest.raises(ValueError):
        annex._write_pages(b"synthetic", 1, BytesIO())


def test_ressourcengrenzen_ohne_auswirkung_auf_testprozess(monkeypatch):
    import resource

    calls = []
    monkeypatch.setattr(resource, "getrlimit", lambda kind: (0, resource.RLIM_INFINITY))

    def set_limit(kind, value):
        calls.append((kind, value))
        if kind == resource.RLIMIT_CPU:
            raise OSError("synthetic")

    monkeypatch.setattr(resource, "setrlimit", set_limit)
    annex._limit_worker()
    assert any(kind == resource.RLIMIT_FSIZE for kind, _ in calls)


def test_sichtbarer_pdf_inhalt_bleibt_im_png():
    def rectangle(writer):
        from pypdf.generic import DecodedStreamObject

        stream = DecodedStreamObject()
        stream.set_data(b"0 0 0 rg 10 10 200 200 re f")
        writer.pages[0][NameObject("/Contents")] = writer._add_object(stream)

    [[page]] = annex.render_pages([attachment(pdf(mutation=rectangle))])
    with Image.open(BytesIO(page)) as image:
        extrema = image.convert("RGB").getextrema()
    assert extrema == ((0, 255), (0, 255), (0, 255))


@pytest.mark.parametrize(
    "values",
    [
        {"Type": NameObject("/Action")},
        {"Type": NameObject("/EmbeddedFile")},
        {"Subtype": NameObject("/Widget")},
        {"Subtype": NameObject("/FileAttachment")},
        {"S": NameObject("/Launch")},
        {"S": NameObject("/URI")},
    ],
)
def test_verbotene_objekttypen_auch_in_verschachtelten_strukturen(values):
    def mutate(writer):
        writer.root_object[NameObject("/Test")] = dictionary(Child=dictionary(**values))

    with pytest.raises(ValueError):
        annex._validate_pdf(pdf(mutation=mutate), 20)


def test_externer_stream_wird_abgelehnt():
    from pypdf.generic import DecodedStreamObject

    def mutate(writer):
        stream = DecodedStreamObject()
        stream.set_data(b"synthetic")
        stream[NameObject("/F")] = TextStringObject("test")
        writer.root_object[NameObject("/Test")] = writer._add_object(stream)

    with pytest.raises(ValueError):
        annex._validate_pdf(pdf(mutation=mutate), 20)


def test_ausgeschoepfte_seiten_und_ausgabebudgets(monkeypatch):
    def run(command, **kwargs):
        output = kwargs["stdout"]
        output.write(b"ANN1" + struct.pack(">I", 20))
        for _ in range(20):
            page = png_header()
            output.write(struct.pack(">I", len(page)) + page)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(annex.subprocess, "run", run)
    with pytest.raises(AttachmentError):
        annex.render_pages([attachment(b"one"), attachment(b"two")])
    monkeypatch.setattr(annex, "_MAX_OUTPUT", 10)
    with pytest.raises(AttachmentError):
        annex.render_pages([attachment(b"one")])


@pytest.mark.parametrize(
    "key,value", [("Type", "/Action"), ("Subtype", "/Widget"), ("S", "/Launch")]
)
def test_indirekte_aktive_namen_werden_aufgeloest(key, value):
    def mutate(writer):
        name = writer._add_object(NameObject(value))
        writer.root_object[NameObject("/Test")] = dictionary(**{key: name})

    with pytest.raises(ValueError):
        annex._validate_pdf(pdf(mutation=mutate), 20)


def test_mixed_page_and_byte_limits(monkeypatch):
    photo = Attachment(id="photo", filename="picture.png").with_content(b"synthetic")
    with pytest.raises(AttachmentError):
        annex.render_pages([photo])
    page = photo.prepared_image(b"image", b"page")
    monkeypatch.setattr(annex, "_MAX_OUTPUT", 3)
    with pytest.raises(AttachmentError):
        annex.render_pages([page])
    monkeypatch.setattr(annex, "_MAX_OUTPUT", 10000)
    monkeypatch.setattr("invoices.contracts.MAX_ATTACHMENT_PAGES", 1)
    with pytest.raises(AttachmentError):
        annex.render_pages([page, attachment(pdf())])


def test_barrierefreie_tabellenzellen_sind_keine_pdf_aktionen():
    from pypdf.generic import NumberObject

    def tagged(writer):
        cells = ArrayObject()
        for tag in ("/TH", "/TD"):
            attributes = ArrayObject(
                [
                    dictionary(O=NameObject("/Table"), RowSpan=NumberObject(1)),
                    dictionary(O=NameObject("/Table"), ColSpan=NumberObject(2)),
                    dictionary(O=NameObject("/Table"), Scope=NameObject("/Column"))
                    if tag == "/TH"
                    else dictionary(
                        O=NameObject("/Table"), Headers=ArrayObject([TextStringObject("C1")])
                    ),
                ]
            )
            cells.append(
                dictionary(Type=NameObject("/StructElem"), S=NameObject(tag), A=attributes)
            )
        writer.root_object[NameObject("/StructTreeRoot")] = dictionary(K=cells)

    data = pdf(mutation=tagged)
    assert annex._validate_pdf(data, 20) == 1
    assert len(annex.render_pages([attachment(data)])[0]) == 1


@pytest.mark.parametrize(
    "kind",
    [
        "action",
        "additional",
        "parent",
        "headers",
        "span",
        "scope",
        "empty",
        "owner",
        "value",
        "stream",
        "negative",
        "leading",
        "repeated",
        "indirect_action",
    ],
)
def test_tabellenattribute_erlauben_keine_aktionen_oder_fremden_daten(kind):
    from pypdf.generic import DecodedStreamObject, NumberObject

    def mutate(writer):
        attr = dictionary(O=NameObject("/Table"), RowSpan=NumberObject(1))
        cell = dictionary(Type=NameObject("/StructElem"), S=NameObject("/TD"), A=attr)
        if kind == "action":
            attr[NameObject("/S")] = NameObject("/URI")
        elif kind == "additional":
            cell[NameObject("/AA")] = DictionaryObject()
        elif kind == "parent":
            cell[NameObject("/S")] = NameObject("/Link")
        elif kind == "headers":
            attr[NameObject("/Headers")] = ArrayObject([dictionary(S=NameObject("/URI"))])
        elif kind == "span":
            attr[NameObject("/ColSpan")] = NumberObject(0)
        elif kind == "scope":
            attr[NameObject("/Scope")] = NameObject("/URI")
        elif kind == "empty":
            cell[NameObject("/A")] = ArrayObject()
        elif kind == "owner":
            attr[NameObject("/O")] = NameObject("/Other")
        elif kind == "value":
            cell[NameObject("/A")] = TextStringObject("not an attribute")
        elif kind == "negative":
            cell[NameObject("/A")] = ArrayObject([attr, NumberObject(-1)])
        elif kind == "leading":
            cell[NameObject("/A")] = ArrayObject([NumberObject(0), attr])
        elif kind == "repeated":
            cell[NameObject("/A")] = ArrayObject([attr, NumberObject(0), NumberObject(1)])
        elif kind == "indirect_action":
            attr[NameObject("/Headers")] = ArrayObject(
                [writer._add_object(dictionary(S=NameObject("/URI")))]
            )
        elif kind == "stream":
            stream = DecodedStreamObject()
            stream.set_data(b"synthetic")
            stream[NameObject("/O")] = NameObject("/Table")
            cell[NameObject("/A")] = writer._add_object(stream)
        writer.root_object[NameObject("/StructTreeRoot")] = dictionary(K=cell)

    with pytest.raises(ValueError):
        annex._validate_pdf(pdf(mutation=mutate), 20)


def test_indirekte_tabellenattribute_mit_optionalem_revisionsstand():
    from pypdf.generic import NumberObject

    def tagged(writer):
        ref = writer._add_object
        attr = dictionary(
            O=ref(NameObject("/Table")),
            RowSpan=ref(NumberObject(1)),
            Headers=ref(ArrayObject([ref(TextStringObject("C1"))])),
        )
        cell = dictionary(
            Type=ref(NameObject("/StructElem")),
            S=ref(NameObject("/TD")),
            A=ref(ArrayObject([ref(attr), NumberObject(0), ref(attr), ref(NumberObject(2))])),
        )
        writer.root_object[NameObject("/StructTreeRoot")] = dictionary(K=cell)

    assert annex._validate_pdf(pdf(mutation=tagged), 20) == 1
