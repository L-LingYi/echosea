FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai

WORKDIR /app

COPY pyproject.toml ./
COPY src ./src
COPY config ./config
COPY deploy/migrations ./deploy/migrations

RUN pip install --no-cache-dir ".[runtime]" \
    && mkdir -p /app/data/stickers

EXPOSE 8093

CMD ["python", "-m", "echosea.app.main"]
