FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DEBIAN_FRONTEND=noninteractive
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt ./
ARG PIP_FIND_LINKS
ARG PIP_TRUSTED_HOST
ARG PIP_NO_INDEX
RUN pip install --no-cache-dir --timeout 120 -r requirements.txt
COPY requirements-api.txt ./
RUN pip install --no-cache-dir --timeout 120 -r requirements-api.txt
COPY backend/ ./backend/
COPY integrations/ ./integrations/
RUN mkdir -p /app/state && useradd -m -u 1000 appuser && chown -R appuser:appuser /app
USER appuser
EXPOSE 8080
CMD ["uvicorn", "backend.api:app", "--host", "0.0.0.0", "--port", "8080"]
