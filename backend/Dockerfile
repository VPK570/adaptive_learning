# Use an official Python runtime as a parent image
FROM python:3.11-slim

# Set environment variables
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

# Peers whose X-Forwarded-For uvicorn believes: Caddy and the frontend on the compose network, which
# may use any private range. Without it every user shares Caddy's address in the login throttle.
# The port must not be reachable except through those proxies (compose publishes only Caddy).
ENV FORWARDED_ALLOW_IPS=127.0.0.1,::1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16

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
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt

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

# Liveness only (process up). docker-compose overrides this with /readyz, which
# also requires SurrealDB and Redis; see docs/HOSTING.md.
HEALTHCHECK --interval=30s --timeout=5s --retries=3 --start-period=60s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8001/healthz')"

# Run the application.
# Exactly ONE worker: the API keeps per-process state (user/course-context caches, per-key
# knowledge-state locks, the LLM concurrency cap). It is async and I/O-bound (the LLM runs
# on the GPU box), so one process serves hundreds of concurrent websockets; bcrypt runs in
# a thread pool. To scale out, run more containers behind Caddy with sticky websockets.
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8001", "--proxy-headers", "--timeout-graceful-shutdown", "20"]
