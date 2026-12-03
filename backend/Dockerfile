FROM python:3.13-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    STORAGE_ROOT=/app/storage \
    HF_HOME=/home/ragbalance/.cache/huggingface

RUN groupadd --system ragbalance && useradd --system --gid ragbalance --create-home ragbalance
WORKDIR /app

COPY pyproject.toml ./
COPY app ./app
COPY alembic ./alembic
COPY alembic.ini ./
RUN pip install --upgrade pip && pip install . && mkdir -p /app/storage "$HF_HOME" \
    && chown -R ragbalance:ragbalance /app /home/ragbalance

USER ragbalance
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
