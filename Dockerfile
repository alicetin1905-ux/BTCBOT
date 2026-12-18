# ---------- dashboard build ----------
FROM node:22-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json* ./
RUN npm ci || npm install
COPY frontend/ ./
RUN npm run build

# ---------- runtime ----------
FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    TRADING_MODE=paper DBP_CONFIG=/app/config/strategy.yaml REPORTS_DIR=/app/reports \
    STATIC_DIR=/app/static DATABASE_URL=sqlite:////app/data/dbpro.sqlite API_PORT=8000
WORKDIR /app
COPY backend/requirements.txt backend/requirements-postgres.txt ./backend/
RUN pip install --no-cache-dir -r backend/requirements-postgres.txt
COPY backend/ ./backend/
COPY config/ ./config/
COPY reports/ ./reports/
COPY --from=web /web/dist ./static
RUN useradd -u 10001 -m dbp && mkdir -p /app/data && chown -R dbp /app/data /app/reports
USER dbp
WORKDIR /app/backend
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=180s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health').status==200 else 1)"
CMD ["python", "-m", "dbpro.main"]
