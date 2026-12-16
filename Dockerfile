FROM python:3.12-slim

RUN pip install --no-cache-dir uv==0.10.12

WORKDIR /srv
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --frozen --no-dev
COPY app ./app

RUN useradd --create-home --uid 1000 demo && mkdir data && chown demo:demo data
USER demo

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s \
  CMD ["/srv/.venv/bin/python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8080/healthz')"]
CMD ["/srv/.venv/bin/uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8080"]
