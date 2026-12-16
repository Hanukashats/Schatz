FROM python@sha256:2ca02f32b4d9d893863367ce07ec1972819f476dd38d8612f2a9cb6a41cbb727
COPY bin/sculta bin/sculpta /engines/
COPY guard.py server.py /app/
COPY bin/local.json /app/engines.json
COPY examples/ /app/examples/
USER 65532:65532
CMD ["python", "-IBu", "/app/server.py"]
