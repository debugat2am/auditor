FROM python:3.12-slim

WORKDIR /app

# Install LibreOffice (non-Windows headless Excel/DOCX fallback), fonts, OpenMP (ONNX), & optional Tesseract CLI.
# python3-uno (same Debian LibreOffice release) lets the system /usr/bin/python3 drive soffice over UNO so the
# IC Note Table of Contents and fields are refreshed before PDF export (see office_bridge.py).
RUN apt-get update && apt-get install -y --no-install-recommends \
    libreoffice-calc \
    libreoffice-writer \
    python3-uno \
    fonts-liberation \
    fonts-dejavu-core \
    tesseract-ocr \
    libgomp1 \
    libgl1 \
    libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY scripts ./scripts
COPY tests ./tests
COPY pyproject.toml ./

ENV PYTHONUNBUFFERED=1
ENV OFFICE_BACKEND=libreoffice
ENV OCR_BACKEND=auto

EXPOSE 8000
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
