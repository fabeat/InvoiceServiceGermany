# Install the pinned toolchain and application.
install:
    uv sync --locked

# Apply schema migrations to DATABASE_URL.
migrate:
    uv run --locked invoices migrate

# Listen only on loopback by default.
serve:
    uv run --locked uvicorn invoices.api:create_app --factory --host 127.0.0.1 --port 8080

# Refresh the JSON and OpenAPI contracts.
export:
    uv run --locked python tools/export.py

# Validate the synthetic hybrid invoice with the local veraPDF CLI.
proof:
    uv run --locked python tools/proof.py reference.pdf
    uv run --locked python tools/demo.py

semgrep:
    semgrep scan --config p/python --metrics=off --disable-version-check --strict --error src tools

check: semgrep
    uv run --locked ruff check .
    uv run --locked ruff format --check .
    uv run --locked pyright
    uv run --locked pytest --cov=src/invoices --cov-fail-under=90
