# Supermodel: Svelte UI built in a Node stage, served by the Python app.

FROM node:24.23.0-alpine3.25 AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

FROM python:3.13.18-slim-trixie
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    SUPERMODEL_DATA=/data \
    SUPERMODEL_MODELS=/models \
    SUPERMODEL_STATIC=/app/static \
    HF_HOME=/data/hf-home
WORKDIR /app
COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/supermodel ./supermodel
COPY --from=web /web/dist ./static

# Runs as any UID (set `user:` in compose); state and models are volumes.
VOLUME ["/data", "/models"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4)"
CMD ["uvicorn", "supermodel.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
