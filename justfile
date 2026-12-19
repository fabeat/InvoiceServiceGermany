# Install the pinned toolchain and application.
install:
    uv sync --locked

# Apply schema migrations to DATABASE_URL.
migrate:
    uv run --locked invoices migrate

# Listen only on loopback by default.
serve:
    uv run --locked uvicorn invoices.api:create_app --factory --host 127.0.0.1 --port 8080

# Open Swagger UI and ReDoc on the local backend, with normal API authorization.
docs:
    API_DOCS_ENABLED=true uv run --locked uvicorn invoices.api:create_app --factory --host 127.0.0.1 --port 8080

# Refresh the JSON and OpenAPI contracts and the Markdown reference.
export:
    uv run --locked python -m tools.export

contract-check: export
    git diff --exit-code -- schemas docs/api.md

# Validate the synthetic hybrid invoice with the local veraPDF CLI.
proof:
    uv run --locked python tools/proof.py reference.pdf
    uv run --locked python tools/demo.py

workflow-check:
    uv run --locked python tools/browser_server.py --workflow

proxy-check:
    bash tools/check-proxy.sh

lint:
    uv run --locked ruff check .
    uv run --locked ruff format --check .

types:
    node --version
    uv run --locked pyright

js-check:
    for script in src/invoices/ui/*.js; do node --check "$script" || exit 1; done
    node --check tools/browser.mjs
    npx --yes @biomejs/biome@2.3.15 lint --error-on-warnings src/invoices/ui/*.js src/invoices/ui/*.css tools/browser.mjs

semgrep-python:
    uvx --python 3.12 --from semgrep==1.189.0 semgrep scan --config p/python --metrics=off --disable-version-check --strict --error src tools

semgrep-javascript:
    uvx --python 3.12 --from semgrep==1.189.0 semgrep scan --config p/javascript --metrics=off --disable-version-check --strict --error src tools

semgrep-project:
    bash tools/semgrep/test.sh
    uvx --python 3.12 --from semgrep==1.189.0 semgrep scan --config tools/semgrep/rules.yaml --metrics=off --disable-version-check --strict --error src/invoices

semgrep: semgrep-python semgrep-javascript semgrep-project

audit:
    uv audit --locked

secrets:
    bash tools/check-secrets.sh

automation:
    actionlint .github/workflows/*.yml
    shellcheck tools/*.sh tools/semgrep/*.sh

quality-tools: audit secrets automation
    uv run --locked bash tools/test-quality.sh
    bash tools/test-secret-history.sh

test:
    uv run --locked pytest

coverage:
    mkdir -p build
    uv run --locked pytest --cov=src/invoices --cov-fail-under=90 --cov-report=term-missing --cov-report=xml:build/coverage.xml --cov-report=html:build/coverage
    uv run --locked bash tools/check-coverage.sh

wheel-check:
    bash tools/ci-wheel.sh

check: quality-tools semgrep js-check lint types coverage contract-check

compose-check:
    python3.14 -I tools/check_compose.py
