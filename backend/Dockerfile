FROM python:3.12-slim

WORKDIR /app

# Install LibreOffice (non-Windows headless Excel/DOCX fallback), fonts, OpenMP (ONNX), & optional Tesseract CLI
RUN apt-get update && apt-get install -y --no-install-recommends \
    libreoffice-calc \
    libreoffice-writer \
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
ENV PORT=8000

EXPOSE 8000
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
