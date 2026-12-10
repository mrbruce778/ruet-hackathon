# --- stage 1: Node bridge (puku-agent-sdk + @puku/puku-cli) ---
FROM node:20-slim AS bridge
WORKDIR /srv/bridge
COPY bridge/package.json bridge/patch-sdk.js ./
RUN npm install --omit=dev --no-audit --no-fund && node patch-sdk.js
COPY bridge/compile.mjs ./

# --- stage 2: Python service + node runtime ---
FROM python:3.12-slim
COPY --from=bridge /usr/local/bin/node /usr/local/bin/node
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY --from=bridge /srv/bridge ./bridge
ENV PORT=8000
EXPOSE 8000
# exactly ONE worker: all night state lives in this process's memory
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --workers 1 --timeout-keep-alive 75"]
