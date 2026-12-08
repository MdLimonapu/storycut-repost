# Slim repost-only Storycut for a Render free web service (512 MB RAM).
# No whisper, OpenShorts or torch. The AI cutter imports are lazy and never run.
FROM node:22-bookworm-slim AS web
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend ./
RUN npm run build

FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    HOME=/home/user DATA_DIR=/tmp/storycut EPHEMERAL_DISK=1 \
    DEFAULT_RESOLUTION=720p DELETE_AFTER_POST=true WATCH_ENABLED=false \
    GEMINI_MODEL=gemini-3.5-flash
RUN apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg fonts-dejavu-core ca-certificates curl unzip tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 1000 --shell /bin/bash user \
    && mkdir -p /tmp/storycut /yt && chown -R 1000:1000 /tmp/storycut /home/user /yt
WORKDIR /app
COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install -r /app/backend/requirements.txt \
    && pip install -U --pre "yt-dlp[default]" \
    && curl -fsSL https://deno.land/install.sh | DENO_INSTALL=/usr/local sh -s -- -y >/dev/null \
    && printf '%s\n' '--remote-components ejs:github' > /etc/yt-dlp.conf
COPY backend/app /app/backend/app
COPY scripts/entrypoint.sh /app/entrypoint.sh
COPY --from=web /src/dist /app/frontend/dist
RUN chmod 755 /app/entrypoint.sh && chown -R 1000:1000 /app/frontend /app/entrypoint.sh
USER 1000
WORKDIR /app/backend
ENTRYPOINT ["/app/entrypoint.sh"]
