FROM python:3.12-slim AS base

# Prevent Python from writing .pyc files / buffering stdout, keep pip quiet
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Install dependencies first so this layer is cached across code changes
COPY requirements.txt .
RUN pip install -r requirements.txt

# Application code
COPY models.py rules.py llm_judge.py guardrails.py engine.py observability.py app.py ./

# Non-root user, writable data dir for the audit log
RUN useradd --create-home --uid 1000 appuser \
    && mkdir -p /app/data \
    && chown -R appuser:appuser /app

USER appuser

ENV AUDIT_LOG_PATH=/app/data/audit_log.jsonl \
    GROQ_MODEL=openai/gpt-oss-120b

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://localhost:8000/health', timeout=3).status == 200 else 1)"

# GROQ_API_KEY is read from the environment at runtime — pass it with
# `docker run -e GROQ_API_KEY=...` or via docker-compose / your orchestrator's
# secrets mechanism. Never bake it into the image.
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
