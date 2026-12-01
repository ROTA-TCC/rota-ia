# syntax=docker/dockerfile:1

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /srv/app

RUN groupadd --system app && useradd --system --gid app --home /srv/app app

COPY pyproject.toml README.md ./
COPY app ./app

ARG INSTALL_GRAPH=false
RUN if [ "$INSTALL_GRAPH" = "true" ]; then \
        pip install ".[graph]"; \
    else \
        pip install .; \
    fi

RUN mkdir -p /data/cache /data/checkpoints && chown -R app:app /data /srv/app

USER app

ENV ROTAS_ENVIRONMENT=production \
    ROTAS_CACHE_DIR=/data/cache \
    ROTAS_GRAPH_CACHE_PATH=/data/cache/graph_sao_paulo.pkl \
    ROTAS_CHECKPOINT_PATH=/data/checkpoints/route_diffusion_sao_paulo.pt

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=3s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)"

# O access log do Uvicorn é redundante: o middleware já emite JSON.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
