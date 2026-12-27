FROM python:3.12-slim-bookworm AS builder
ENV PIP_NO_CACHE_DIR=1 POETRY_NO_INTERACTION=1
RUN pip install poetry==2.5.3
RUN python -m venv /opt/venv
ENV VIRTUAL_ENV=/opt/venv PATH="/opt/venv/bin:$PATH"
WORKDIR /app
COPY pyproject.toml poetry.lock ./
RUN poetry install --only main --no-root --no-ansi
COPY deploy/requirements.txt /tmp/server-requirements.txt
RUN pip install -r /tmp/server-requirements.txt && pip check

FROM python:3.12-slim-bookworm AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    DJANGO_LOAD_DOTENV=false PATH="/opt/venv/bin:$PATH"
RUN groupadd --gid 10001 app && useradd --uid 10001 --gid app app
WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
COPY --chown=app:app manage.py ./
COPY --chown=app:app config ./config
COPY --chown=app:app users ./users
COPY --chown=app:app habits ./habits
COPY --chown=app:app notifications ./notifications
RUN mkdir -p /app/staticfiles /app/beat && chown -R app:app /app
USER app
EXPOSE 8000
CMD ["gunicorn", "config.wsgi:application", "--bind=0.0.0.0:8000", "--workers=2", "--access-logfile=-", "--error-logfile=-"]
