FROM node:24-bookworm-slim AS assets
WORKDIR /build
COPY web/ ./
RUN npm ci --ignore-scripts --no-audit --no-fund && npm run build

WORKDIR /signer
COPY signer/ ./
RUN npm ci --omit=dev --ignore-scripts --no-audit --no-fund && node check.mjs

FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    ADMARKET_CLOUD=1 DATA_DIR=/data PORT=8765 PAYMENT_MODE=sandbox \
    ENABLE_LIVE_STARS=no ENABLE_TON_SEND=no ALLOW_TEST_POSTS=no
WORKDIR /app
COPY requirements.txt /requirements.txt
RUN python -m pip install --no-cache-dir --disable-pip-version-check -r /requirements.txt && \
    python -m pip check

COPY --from=assets /usr/local/bin/node /usr/local/bin/node
COPY --from=assets /build/dist/ web/dist/
COPY --from=assets /signer/node_modules/ signer/node_modules/
COPY signer/wallet.mjs signer/
COPY app/ app/
COPY cloud_boot.py /opt/cloud_boot.py
RUN chmod -R a+rX /app && chmod 644 /opt/cloud_boot.py && mkdir -p /data && \
    node --version && \
    python -c "import os; os.setgroups([]); os.setgid(10001); os.setuid(10001); import app.bot"
EXPOSE 8765
STOPSIGNAL SIGTERM
ENTRYPOINT ["python", "-I", "/opt/cloud_boot.py"]
CMD ["python", "-m", "app.bot"]
