FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY proxy.py /app/proxy.py

ENV LISTEN_PORT=8080
EXPOSE 8080

CMD ["sh", "-c", "uvicorn proxy:app --host 0.0.0.0 --port ${LISTEN_PORT}"]
