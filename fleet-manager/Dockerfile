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
CMD ["python", "app.py"]
