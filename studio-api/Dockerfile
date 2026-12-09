FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY studio-api/requirements*.txt ./
ARG STUDIO_REQUIREMENTS=requirements-crawl.txt
RUN pip install --no-cache-dir -r "$STUDIO_REQUIREMENTS" && useradd --system --create-home studio
COPY studio-api/*.py ./
COPY studio-api/agents ./agents
COPY backend/agents/visual_content_agent.py ./agents/visual_content_agent.py
USER studio
EXPOSE 8000
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
