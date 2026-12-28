FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy \
    PATH=/opt/venv/bin:$PATH \
    VINREVIEW_DATA=/data STATIC_ROOT=/static
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev
COPY manage.py ./
COPY config config
COPY core core
COPY mail mail
COPY web web
RUN useradd --uid 10001 app \
    && install -d -o app -g app -m 700 /data /data/pdf \
    && install -d -o app -g app /static
USER app
CMD ["gunicorn", "config.wsgi", "--bind=0.0.0.0:8000", "--workers=3", "--timeout=60", "--worker-tmp=/dev/shm", "--access-logfile=-"]
