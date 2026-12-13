# OrderWatch India: one image for the API (with the built dashboard) and the worker.
#
#   docker compose up -d          (see docker-compose.yml and the README)
#
# Base images are build arguments so a mirror or a proxy-trusting base can be swapped in:
#   docker build --build-arg PYTHON_IMAGE=mirror.gcr.io/library/python:3.13-slim-trixie .
# WITH_OCR=false builds without Tesseract (see below).
#
# The Python stage must be Debian 13 (trixie) or newer: BSE's API refuses the TLS handshake of the
# OpenSSL 3.0 in Debian 12 (bookworm) with a 403, while OpenSSL 3.5 is served (tested 11 Dec 2026,
# same network, same requests code). Nothing is impersonated: it is the system's own OpenSSL.
ARG NODE_IMAGE=node:22-bookworm-slim
ARG PYTHON_IMAGE=python:3.13-slim-trixie

# -- the dashboard ---------------------------------------------------------------------------------
FROM ${NODE_IMAGE} AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# -- the backend -------------------------------------------------------------------------------------
FROM ${PYTHON_IMAGE} AS app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1 \
    UV_PYTHON_DOWNLOADS=never
# Tesseract (English + Hindi) reads scanned filings; poppler is not needed (pypdfium2 renders pages).
# --build-arg WITH_OCR=false leaves it out (for a network without the Debian mirror): scanned
# filings then go to the review queue instead of being read.
ARG WITH_OCR=true
RUN if [ "$WITH_OCR" = "true" ]; then \
      apt-get update \
      && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng tesseract-ocr-hin \
      && rm -rf /var/lib/apt/lists/*; \
    fi
RUN pip install --no-cache-dir uv==0.11.32
WORKDIR /app/backend
# dependencies first (cached while only the code changes)
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --extra postgres --no-install-project
COPY backend/ ./
RUN uv sync --frozen --no-dev --extra postgres
COPY --from=web /web/dist /app/frontend/dist

ENV PATH="/app/backend/.venv/bin:$PATH" \
    GOVORDERS_VAR_DIR=/data/var \
    GOVORDERS_CORPUS_DIR=/data/corpus
RUN useradd --create-home --uid 10001 app && mkdir -p /data/var /data/corpus && chown -R app /data
USER app
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=60s --timeout=5s --start-period=30s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)" || exit 1
CMD ["govorders", "serve", "--host", "0.0.0.0", "--port", "8000"]
