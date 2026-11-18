FROM python@sha256:48d884813cf44e927cf64c5529dd630dd3b18338c6dc727991eef9b71e934a20

COPY --chmod=0755 services/worker/guest/fixture_init.py /init
COPY --chmod=0755 services/runner/preview.patch /usr/local/lib/formationai/preview.patch
COPY --chmod=0755 tests/fixtures/sample-api/app.py /usr/local/lib/formationai/app.py
COPY --chmod=0755 tests/fixtures/sample-api/tests/test_app.py /usr/local/lib/formationai/test_app.py
