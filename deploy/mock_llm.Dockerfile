# syntax=docker/dockerfile:1
# Deterministic mock LLM for the E2E compose overlay (deploy/docker-compose.e2e.yml).
# Stdlib-only http server: no deps, no network beyond the compose network.
FROM python:3.12-slim
COPY mock_llm.py /app/mock_llm.py
ENV PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["python", "/app/mock_llm.py"]