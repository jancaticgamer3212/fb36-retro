FROM python:3.12-slim

WORKDIR /app
COPY backend/server.py /app/backend/server.py
COPY backend/web /app/backend/web

ENV FB36_DATA_DIR=/data \
    PORT=8090
VOLUME ["/data"]
EXPOSE 8090

CMD ["sh", "-c", "python /app/backend/server.py --host 0.0.0.0 --port ${PORT:-8090}"]
