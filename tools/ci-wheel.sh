#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
project_root=$PWD
scratch=$(mktemp -d /tmp/invoice-wheel.XXXXXXXX)
trap 'rm -rf -- "$scratch"' EXIT

uv build --wheel --out-dir "$scratch/wheels"
wheels=("$scratch"/wheels/*.whl)
[[ ${#wheels[@]} -eq 1 && -f "${wheels[0]}" ]]

uv run --locked python - "${wheels[0]}" <<'PYTHON'
import sys
from zipfile import ZipFile

required = {
    "invoices/client.py",
    "invoices/uploads.py",
    "invoices/documents/annex.py",
    "invoices/documents/photos.py",
    "invoices/checksum.py",
    "invoices/document_check.py",
    "invoices/ui/app.js",
    "invoices/ui/design.js",
    "invoices/ui/tax-rate.js",
    "invoices/ui/templates/tax-rate.html",
    "invoices/documents/tax.typ",
    "invoices/documents/payment.typ",
    "invoices/documents/contacts.typ",
    "invoices/documents/units.py",
    "invoices/migrations/versions/0011_large_attachments.py",
    "invoices/migrations/versions/0012_line_discounts.py",
    "invoices/ui/design.css",
    "invoices/ui/smtp.js",
    "invoices/ui/delivery.js",
    "invoices/ui/templates/smtp.html",
    "invoices/migrations/versions/0005_company_mail.py",
    "invoices/migrations/versions/0004_archive_receipts.py",
    "invoices/ui/archive.js",
    "invoices/ui/templates/archive.html",
    "invoices/migrations/versions/0003_archive_settings.py",
    "invoices/ui/http.js",
    "invoices/ui/issuer.js",
    "invoices/ui/issuer.css",
    "invoices/ui/templates/issuer.html",
    "invoices/ui/templates/design.html",
    "invoices/ui/style.css",
    "invoices/ui/templates/base.html",
    "invoices/ui/templates/list.html",
    "invoices/ui/templates/new.html",
    "invoices/ui/templates/detail.html",
    "invoices/ui/templates/icons.html",
    "invoices/documents/classic.typ",
    "invoices/documents/modern.typ",
    "invoices/documents/annex.typ",
    "invoices/documents/minimal.typ",
    "invoices/documents/plain.typ",
    "invoices/documents/fonts/LiberationSans-Regular.ttf",
    "invoices/documents/fonts/LiberationSans-Bold.ttf",
    "invoices/documents/fonts/OFL.txt",
    "invoices/documents/standard.typ",
    "invoices/documents/palette.typ",
    "invoices/documents/position.typ",
    "invoices/migrations/env.py",
    "invoices/migrations/script.py.mako",
    "invoices/migrations/versions/0001_issuers.py",
    "invoices/migrations/versions/0002_invoice_lifecycle.py",
}
with ZipFile(sys.argv[1]) as wheel:
    missing = required.difference(wheel.namelist())
if missing:
    raise SystemExit(f"Missing wheel files: {sorted(missing)}")
PYTHON

# Install the locked runtime dependencies before testing the built wheel.
UV_PROJECT_ENVIRONMENT="$scratch/venv" uv sync --locked --no-build --no-dev --no-install-project
uv pip install --no-build --python "$scratch/venv/bin/python" --no-deps "${wheels[0]}"
(
    cd "$scratch"
    "$scratch/venv/bin/python" -I -c 'from invoices.api import create_app; assert callable(create_app)'
    "$scratch/venv/bin/python" -I - "$project_root/examples/reference.xml" <<'PYTHON'
import sys
from io import BytesIO
from pathlib import Path

import png
from PIL import Image

from invoices.checksum import content_digest
from invoices.document_check import check_document
from invoices.documents.photos import prepare_image

xml = Path(sys.argv[1]).read_bytes()
check_document(xml, "xml", content_digest(xml))

buf = BytesIO()
key = (32768, 0, 0)
png.Writer(2, 1, bitdepth=16, greyscale=False, transparent=key).write(buf, [[*key, 32769, 0, 0]])
original, page = prepare_image(buf.getvalue(), "image/png", False)
assert original == buf.getvalue()
with Image.open(BytesIO(page)) as image:
    assert image.getpixel((0, 0)) == (255, 255, 255)
    assert image.getpixel((1, 0)) == (128, 0, 0)
PYTHON
    "$scratch/venv/bin/invoices" --help
    "$scratch/venv/bin/invoices" issue --help
    cp "$project_root/tools/check_native.py" "$scratch/check_native.py"
    cp "$project_root/examples/issuer.json" "$scratch/issuer.json"
    "$scratch/venv/bin/python" -I "$scratch/check_native.py"
)
