# Stage 1: Build static Web Console bundle (zero Node runtime in final image)
FROM node:20-alpine AS web-builder

WORKDIR /web

COPY web/package.json web/package-lock.json ./
RUN npm ci

COPY web/ ./
RUN npm run build

# Stage 2: Lightweight Python 3.11 runtime hosting EchoSea + built SPA
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai

WORKDIR /app

COPY pyproject.toml ./
COPY src ./src
COPY config ./config
COPY deploy/migrations ./deploy/migrations
COPY --from=web-builder /web/dist ./web/dist

RUN pip install --no-cache-dir ".[runtime]" \
    && mkdir -p /app/data/stickers

EXPOSE 8093

CMD ["python", "-m", "echosea.app.main"]
