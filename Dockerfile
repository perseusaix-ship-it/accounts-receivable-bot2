# Bot 2 — Accounts Receivable, free live deploy (Render Free)
# Python 3.12 slim, FastAPI + Uvicorn only. No secrets in this image.
# Render sets $PORT; uvicorn binds 0.0.0.0:$PORT.
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY data ./data
EXPOSE 8000
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
