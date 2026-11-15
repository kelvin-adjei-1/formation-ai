FROM python:3.13-slim
WORKDIR /app
COPY services/orchestrator/requirements.txt .
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir -r requirements.txt && useradd --uid 10001 --create-home service
COPY services/orchestrator/main.py .
COPY tests/fixtures/sample-api.bundle /tmp/sample-api.bundle
COPY services/api/fixture-commit.txt /app/fixture-commit.txt
RUN git clone --bare /tmp/sample-api.bundle /app/fixture.git && rm /tmp/sample-api.bundle \
    && git --git-dir=/app/fixture.git cat-file -e "$(tr -d '\r\n' </app/fixture-commit.txt)^{commit}"
USER service
EXPOSE 8000
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
