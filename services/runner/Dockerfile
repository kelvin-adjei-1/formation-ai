FROM python:3.13-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 10001 --create-home --shell /usr/sbin/nologin runner

WORKDIR /opt/runner
COPY services/runner/runner.py services/runner/fixture_policy.py services/runner/preview.patch ./
COPY tests/fixtures/sample-api.bundle /opt/fixture/sample-api.bundle

USER 10001:10001
ENV HOME=/tmp \
    GIT_CONFIG_NOSYSTEM=1 \
    GIT_CONFIG_GLOBAL=/dev/null \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_INDEX=1

ENTRYPOINT ["python", "/opt/runner/runner.py"]
