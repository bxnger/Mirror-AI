FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app app
COPY scripts scripts
COPY web web

# Run as an unprivileged user. The code stays root-owned (read-only for the app);
# only /srv/data is writable, for the SQLite fallback when no DATABASE_URL is given.
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin mirror \
    && mkdir -p /srv/data && chown mirror /srv/data
ENV DATABASE_URL=sqlite:////srv/data/mirror_ai.db
USER mirror

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=2)"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
