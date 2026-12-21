# Optional: run forti-se-mcp on a home server / NAS on your local network.
#   docker build -t forti-se-mcp .
#   docker run -d --name forti-se -p 8765:8765 -v forti-se-data:/data forti-se-mcp
# Clients: claude mcp add --transport http forti-se http://<host>:8765/mcp
FROM python:3.12-slim

ENV UV_SYSTEM_PYTHON=1 \
    FORTI_SE_DATA_DIR=/data \
    FORTI_SE_MODEL_CACHE=/data/cache \
    PYTHONUNBUFFERED=1

RUN pip install --no-cache-dir uv
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN uv pip install --system --no-cache .

VOLUME /data
EXPOSE 8765
# Downloads the databases on first start, then checks GitHub once a day.
CMD ["forti-se-mcp", "serve", "--http", "--host", "0.0.0.0", "--port", "8765"]
