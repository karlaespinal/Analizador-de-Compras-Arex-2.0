# Build with --platform linux/amd64 (Cloudflare Containers).
FROM python:3.12-slim-bookworm AS service
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 \
    NUMEXPR_NUM_THREADS=1 AREX_CONCURRENCY=16
WORKDIR /app
RUN test "$(dpkg --print-architecture)" = amd64 && apt-get update \
    && apt-get install -y --no-install-recommends libodbc2 fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 10001 --create-home arex
COPY backend/requirements.txt backend/
COPY infra/requirements.txt infra/constraints.txt infra/
RUN python -m pip install --no-cache-dir --only-binary=:all: -c infra/constraints.txt -r infra/requirements.txt && python -m pip check
COPY backend/ backend/
COPY core/ core/
COPY config/ config/
COPY database/ database/
COPY frontend/native/js/ frontend/native/js/
COPY frontend/native/css/ frontend/native/css/
COPY frontend/native/index.html frontend/native/favicon.ico frontend/native/
COPY infra/start.py infra/
USER 10001
EXPOSE 8080
HEALTHCHECK --start-period=45s --interval=30s --timeout=5s --retries=3 \
 CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/v1/health', timeout=4).close()"]
CMD ["python", "-m", "infra.start"]

# Only the three approved public templates are allowed by .dockerignore.
FROM service AS legal-preview
COPY frontend/native/legal/ frontend/native/legal/

FROM legal-preview AS release
