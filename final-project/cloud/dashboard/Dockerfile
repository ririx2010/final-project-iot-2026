FROM python:3.9-slim
WORKDIR /app
RUN pip install fastapi uvicorn influxdb-client jinja2 confluent-kafka python-multipart aiofiles
COPY . .
# -u: unbuffered so SSE/logging flush immediately for the live demo.
CMD ["python", "-u", "app.py"]
