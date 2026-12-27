FROM python:3.15-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app/src PAYGUARD_BIND=0.0.0.0
WORKDIR /app
COPY requirements-web.txt .
RUN pip install --no-cache-dir --only-binary=:all: -r requirements-web.txt
COPY src src
COPY sql/app sql/app
RUN useradd --system --no-create-home payguard
USER payguard
EXPOSE 8765
HEALTHCHECK --interval=30s --timeout=3s CMD ["python", "-c", "import os,urllib.request as u; u.urlopen('http://127.0.0.1:'+os.environ.get('PORT','8765')+'/healthz')"]
CMD ["python", "-m", "p2p.web.app"]
