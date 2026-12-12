# Use an official Python runtime as a parent image
FROM python:3.11-slim

# Set environment variables
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

# Install system deps for OCR
RUN apt-get update && apt-get install -y --no-install-recommends \
    poppler-utils \
    tesseract-ocr \
    && rm -rf /var/lib/apt/lists/*

# Create non-root user
RUN groupadd -r appuser && useradd -r -g appuser -d /app appuser

# Set the working directory in the container
WORKDIR /app

# Copy the requirements file into the container at /app
COPY requirements.txt .

# Upgrade pip and install dependencies
RUN pip install --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt

# Pre-download nltk tokenizer data so it's baked into the image
ENV NLTK_DATA=/usr/local/share/nltk_data
RUN python -c "import nltk; nltk.download('punkt', download_dir='/usr/local/share/nltk_data'); nltk.download('punkt_tab', download_dir='/usr/local/share/nltk_data')"

# Pre-download tiktoken BPE data so chunking works offline
ENV TIKTOKEN_CACHE_DIR=/usr/local/share/tiktoken
RUN python -c "import tiktoken; tiktoken.get_encoding('cl100k_base')"

# Copy the current directory contents into the container at /app
COPY . .

# Prepare writable storage/upload directories for non-root user
RUN mkdir -p /app/storage /app/uploads \
    && chown -R appuser:appuser /app

USER appuser

# Expose the port the app runs on
EXPOSE 8001

HEALTHCHECK --interval=30s --timeout=5s --retries=3 --start-period=60s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8001/healthz')"

# Run the application
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8001"]
