FROM node:24-bookworm-slim AS assets
# Bind mounts are read-only and short-lived. Only built assets and production signer
# dependencies cross into the Python image. Optional build_ca is for private TLS proxies.
RUN --mount=type=bind,source=web,target=/src/web \
    --mount=type=bind,source=signer,target=/src/signer \
    --mount=type=secret,id=build_ca \
    set -eu; \
    if [ -f /run/secrets/build_ca ]; then export NODE_EXTRA_CA_CERTS=/run/secrets/build_ca; fi; \
    mkdir -p /out/web /out/signer /build; \
    cp -R /src/web/index.html /src/web/package*.json /src/web/tsconfig.json /src/web/public /src/web/src /build/; \
    cd /build; npm ci --ignore-scripts --no-audit --no-fund; npm run build; \
    mv dist /out/web/; \
    cd /out/signer; cp /src/signer/package*.json /src/signer/*.mjs ./; \
    npm ci --omit=dev --ignore-scripts --no-audit --no-fund; node check.mjs; \
    rm check.mjs package*.json

FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    ADMARKET_CLOUD=1 DATA_DIR=/data PORT=8765 PAYMENT_MODE=sandbox \
    ENABLE_LIVE_STARS=no ENABLE_TON_SEND=no ALLOW_TEST_POSTS=no
WORKDIR /app
RUN --mount=type=bind,source=requirements.txt,target=/requirements.txt \
    --mount=type=secret,id=build_ca \
    set -eu; \
    if [ -f /run/secrets/build_ca ]; then export PIP_CERT=/run/secrets/build_ca; fi; \
    python -m pip install --no-cache-dir --disable-pip-version-check -r /requirements.txt; \
    python -m pip check
RUN --mount=type=bind,from=assets,source=/usr/local/bin/node,target=/node \
    --mount=type=bind,from=assets,source=/out,target=/assets \
    install -m 755 /node /usr/local/bin/node && node --version && \
    cp -R /assets/. /app/ && chmod -R a+rX /app && mkdir /data
RUN --mount=type=bind,source=app,target=/src \
    --mount=type=bind,source=cloud_boot.py,target=/boot.py \
    install -d -m 755 app && install -m 644 /src/*.py /src/*.sql app/ && \
    install -m 644 /boot.py /opt/cloud_boot.py && \
    python -c "import os; os.setgroups([]); os.setgid(10001); os.setuid(10001); import app.bot"
EXPOSE 8765
STOPSIGNAL SIGTERM
ENTRYPOINT ["python", "-I", "/opt/cloud_boot.py"]
CMD ["python", "-m", "app.bot"]
