FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY backend/requirements.lock .
RUN pip install --no-deps -r requirements.lock
COPY backend/alembic.ini ./
COPY backend/migrations ./migrations
COPY backend/apply_app ./apply_app
USER 1000:1000
CMD ["uvicorn", "apply_app.api.app:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
