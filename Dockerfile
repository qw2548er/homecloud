FROM python:3.12-slim

WORKDIR /app
COPY server.py .
COPY static ./static

ENV HC_ROOT=/data \
    HC_PORT=8899 \
    HC_NAME=我的云盘

VOLUME ["/data"]
EXPOSE 8899

CMD ["python", "server.py"]
