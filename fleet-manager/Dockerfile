FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
# Pre-create data directory and run as dedicated non-privileged user
RUN useradd -u 10001 -m miner \
    && mkdir -p /app/data \
    && chmod 700 /app/data \
    && chown -R miner:miner /app
USER miner
EXPOSE 8080
VOLUME /app/data
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=3)" || exit 1
CMD ["python", "app.py"]
