FROM python:3.11.15-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

ARG BOT_UID=1000
ARG BOT_GID=1000
RUN groupadd --gid "${BOT_GID}" bot \
    && useradd --uid "${BOT_UID}" --gid bot --no-create-home --home-dir /nonexistent bot

COPY pyproject.toml requirements.lock README.md ./
COPY src ./src
RUN python -m pip install --no-cache-dir -r requirements.lock \
    && python -m pip install --no-cache-dir --no-deps .

RUN mkdir -p /app/data && chown bot:bot /app/data
USER bot

CMD ["python", "-m", "community_helper"]
