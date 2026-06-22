FROM python:3.9-slim
WORKDIR /app
RUN pip install confluent-kafka influxdb-client paho-mqtt
COPY . .
RUN chmod +x entrypoint.sh
RUN mkdir -p /data
# -u: unbuffered stdout; entrypoint runs telegram_bot + stream_processor.
CMD ["./entrypoint.sh"]
