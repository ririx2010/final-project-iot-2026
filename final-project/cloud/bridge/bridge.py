import paho.mqtt.client as mqtt
from confluent_kafka import Producer
import os
import json

MQTT_BROKER = os.getenv("MQTT_BROKER", "localhost")
KAFKA_BROKER = os.getenv("KAFKA_BROKER", "localhost:9092")
TOPIC_MAP = {
    "factory/smartgrid/prediction": "iot_predictions",
    "factory/smartgrid/telemetry": "iot_telemetry"
}

# Kafka Configuration
p = Producer({'bootstrap.servers': KAFKA_BROKER})

def delivery_report(err, msg):
    if err is not None:
        print(f'Message delivery failed: {err}')

def on_connect(client, userdata, flags, rc):
    print(f"Connected to MQTT with result code {rc}")
    for topic in TOPIC_MAP.keys():
        client.subscribe(topic)

def on_message(client, userdata, msg):
    kafka_topic = TOPIC_MAP.get(msg.topic, "iot_default")
    print(f"Forwarding {msg.topic} to Kafka {kafka_topic}")
    p.produce(kafka_topic, msg.payload, callback=delivery_report)
    p.flush()

client = mqtt.Client()
client.on_connect = on_connect
client.on_message = on_message

client.connect(MQTT_BROKER, 1883, 60)
client.loop_forever()
