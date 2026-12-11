FROM python:3.13-slim-bookworm@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --uid 10001 --create-home ryadom && mkdir /sources && chown ryadom /sources
COPY backend/ backend/
COPY web/ web/
COPY excel/ excel/
COPY tests/ tests/
COPY server.py .
COPY deploy/import_legacy.py deploy/import_legacy.py
USER ryadom
RUN python -c "import server; import backend.provider_service"
CMD ["python", "server.py"]
