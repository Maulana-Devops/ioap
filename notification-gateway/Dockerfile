# IOAP Notification Gateway (Day 4 Stage 4A)
# Minimal runtime image for FastAPI + Uvicorn. No secrets, no tests.

FROM python:3.11.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Explicit non-root runtime identity.
RUN groupadd --gid 10001 ioap \
    && useradd --uid 10001 --gid 10001 --shell /usr/sbin/nologin --create-home --home-dir /home/ioap ioap

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN python -m pip install --upgrade pip \
    && python -m pip install --no-cache-dir -r /app/requirements.txt

# Copy only runtime application code.
COPY app /app/app

# Ensure runtime user owns only what is needed (app is read-only in practice).
RUN chown -R 10001:10001 /app

USER 10001:10001

EXPOSE 8080

# Single worker: in-memory idempotency is process-local (MVP constraint).
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8080", "--workers", "1"]
