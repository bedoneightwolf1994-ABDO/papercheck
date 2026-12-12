# Paper check bot, container image.
#
# Chromium is installed from Playwright's own build, with the system libraries it
# needs. PAPERCHECK_HOME keeps the browser profile and reports on a volume, so a
# restart does not lose the QuillBot session.
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PAPERCHECK_HOME=/data \
    PAPERCHECK_HEADLESS=1

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
 && python -m playwright install --with-deps chromium

COPY papercheck ./papercheck
COPY README.md ./

RUN mkdir -p /data && chmod 700 /data
VOLUME ["/data"]

# Secrets come from the environment only: see README.md for the variable names.
CMD ["python", "-m", "papercheck.telegram_bot"]
