FROM python:3.12-slim AS base

# Keep image layers cache-friendly: deps first, code second, so a code
# change doesn't force a full pip re-install.
WORKDIR /srv

RUN apt-get update && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/app ./app
COPY frontend ./frontend

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
    CMD curl -fsS http://localhost:8000/healthz || exit 1

# A single uvicorn worker is intentional for this MVP: state (tickets,
# metrics aggregator) lives in-process, so multiple workers would each have
# their own inconsistent view of it. Scale this out by moving that state to
# Redis/Postgres first -- see docs/ARCHITECTURE.md -- then raise --workers.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
