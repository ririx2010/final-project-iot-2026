#!/usr/bin/env bash
# ============================================================================
#  mTLS test PKI generator — Final Project Track 3 (W7 Security)
# ----------------------------------------------------------------------------
#  Creates a SELF-SIGNED demo CA, a broker (server) certificate, and an ESP32
#  (client) certificate so the device can establish Mutual TLS with mosquitto.
#
#  *** TEST-ONLY MATERIAL. Never ship these in production. ***
#  The CA is created on the spot and trusted only by this demo stack.
# ============================================================================
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)/mosquitto/certs"
mkdir -p "$DIR"
cd "$DIR"

echo "[1/3] Generating demo CA..."
openssl req -x509 -newkey rsa:2048 -nodes \
    -keyout ca.key -out ca.crt \
    -days 3650 -subj "/CN=IoT-Track3-Demo-CA" \
    -addext "basicConstraints=critical,CA:TRUE" >/dev/null 2>&1

echo "[2/3] Generating broker (server) certificate..."
openssl req -newkey rsa:2048 -nodes \
    -keyout server.key -out server.csr \
    -subj "/CN=mosquitto" >/dev/null 2>&1
openssl x509 -req -in server.csr -CA ca.crt -CAkey ca.key -CAcreateserial \
    -out server.crt -days 825 -sha256 >/dev/null 2>&1 \
    -extfile <(printf "subjectAltName=DNS:mosquitto,DNS:localhost,IP:127.0.0.1\nextendedKeyUsage=serverAuth\nbasicConstraints=critical,CA:FALSE")

echo "[3/3] Generating ESP32 (client) certificate..."
openssl req -newkey rsa:2048 -nodes \
    -keyout client.key -out client.csr \
    -subj "/CN=H2A025002_Home" >/dev/null 2>&1
openssl x509 -req -in client.csr -CA ca.crt -CAkey ca.key -CAcreateserial \
    -out client.crt -days 825 -sha256 >/dev/null 2>&1 \
    -extfile <(printf "extendedKeyUsage=clientAuth\nbasicConstraints=critical,CA:FALSE")

# mosquitto runs as uid 1883 inside the container; make files world-readable so
# the broker can read them. (Acceptable for TEST-ONLY PKI; tighten in prod.)
chmod 644 ca.crt server.crt server.key client.crt client.key

echo
echo "PKI generated in: $DIR"
ls -la "$DIR"
echo
echo "Verify client cert chain against CA:"
openssl verify -CAfile ca.crt client.crt server.crt
