FROM python:3.15-slim-trixie AS runtime-base

RUN apt-get update \
    && apt-get install -y --no-install-recommends default-jre-headless \
    && rm -rf /var/lib/apt/lists/*

FROM runtime-base AS build

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl unzip perl \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --only-binary :all: --no-cache-dir uv==0.13.7

WORKDIR /app
COPY tools/install-verapdf.sh tools/verapdf-install.xml ./tools/
RUN bash tools/install-verapdf.sh /opt/verapdf

COPY pyproject.toml uv.lock ./
COPY src/ ./src/
ENV UV_PROJECT_ENVIRONMENT=/opt/venv UV_PYTHON_DOWNLOADS=never
RUN uv sync --locked --no-dev --no-build --no-install-project \
    && uv build --wheel --no-build \
    && uv pip install --python /opt/venv/bin/python --no-build --no-deps dist/*.whl

FROM runtime-base AS runtime

RUN useradd --system --uid 10001 --create-home --home-dir /home/invoices \
      --shell /usr/sbin/nologin invoices \
    && install -d -m 0700 -o invoices -g invoices /data /data/archive

COPY --from=build /opt/venv /opt/venv
COPY --from=build /opt/verapdf /opt/verapdf
WORKDIR /app
COPY examples/issuer.json examples/invoice.json ./examples/

ENV PATH="/opt/venv/bin:/opt/verapdf:${PATH}" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    DATABASE_URL=sqlite:////data/invoices.db \
    ARCHIVE_ROOT=/data/archive
USER invoices
VOLUME ["/data"]
EXPOSE 8080
CMD ["sh", "-c", "invoices migrate && exec uvicorn invoices.api:create_app --factory --host 0.0.0.0 --port 8080 --no-access-log --no-proxy-headers"]
