FROM python:3.13-slim-bookworm
WORKDIR /app
COPY server.py .
COPY references/catalog.v1.json ./references/catalog.v1.json
ENV HOH_HTTP_HOST=0.0.0.0 HOH_HTTP_PORT=8766 HOH_HOME=/data HOH_CHRONOLOGY_AUTH_FILE=/config/principals.json HOH_CHRONOLOGY_PROJECT=demo
USER 10001:10001
HEALTHCHECK --interval=10s --timeout=3s CMD ["python3", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8766/health',timeout=2).close()"]
ENTRYPOINT ["python3", "-IBu", "server.py"]
