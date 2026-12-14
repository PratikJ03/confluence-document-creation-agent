FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt requirements-api.txt ./
RUN pip install --no-cache-dir -r requirements.txt -r requirements-api.txt
COPY backend/ ./backend/
COPY integrations/aws.py ./integrations/aws.py
COPY integrations/atlassian/ ./integrations/atlassian/
COPY integrations/llm/ ./integrations/llm/
COPY integrations/agentcore/ ./integrations/agentcore/
COPY integrations/__init__.py ./integrations/__init__.py
RUN useradd -m -u 1000 appuser
USER appuser
EXPOSE 8080
CMD ["uvicorn", "integrations.agentcore.runtime:app", "--host", "0.0.0.0", "--port", "8080"]
