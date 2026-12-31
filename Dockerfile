FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATABASE_PATH=/data/dpp_audit.db

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY dpp_audit ./dpp_audit
COPY ui ./ui

RUN useradd --system --uid 10001 --create-home app \
    && mkdir /data \
    && chown app:app /data

USER app
EXPOSE 8000

CMD ["uvicorn", "dpp_audit.web_app:app", "--host", "0.0.0.0", "--port", "8000"]
