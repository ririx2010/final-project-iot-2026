FROM python:3.9-slim
WORKDIR /app
RUN pip install paho-mqtt confluent-kafka
COPY . .
CMD ["python", "bridge.py"]
