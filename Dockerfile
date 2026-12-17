FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && pip check
COPY relay relay
USER 10001:10001
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=6s --start-period=25s --retries=4 CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/ready',timeout=5)"
CMD ["python","-m","uvicorn","relay.api:factory","--factory","--host","0.0.0.0","--port","8080","--limit-concurrency","64","--no-proxy-headers"]
