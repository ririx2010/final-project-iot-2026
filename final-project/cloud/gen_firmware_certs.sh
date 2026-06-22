#!/usr/bin/env bash
# ============================================================================
#  Emit edge/src/certs.h from the generated mTLS PKI (CA + client cert + key)
#  so the ESP32 firmware can establish Mutual TLS with mosquitto.
#  Re-run after regenerating certs (cloud/gen_certs.sh).
# ============================================================================
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CERTS="$ROOT/cloud/mosquitto/certs"
OUT="$ROOT/edge/src/certs.h"

emit() {  # emit <array_name> <pem_file>
    local name="$1" file="$2"
    printf '\nconst char %s[] PROGMEM = R"CERT(\n' "$name"
    cat "$file"
    printf ')CERT";\n'
}

{
    echo "// ============================================================================"
    echo "//  certs.h — AUTO-GENERATED. Do not edit by hand."
    echo "//  Run: cloud/gen_firmware_certs.sh  (after cloud/gen_certs.sh)"
    echo "//"
    echo "//  TEST-ONLY PKI for the mTLS demo (W7). The CA below is self-signed and"
    echo "//  trusted only by this demo mosquitto instance."
    echo "// ============================================================================"
    echo "#pragma once"
    emit "MQTT_CA_CERT"    "$CERTS/ca.crt"
    emit "MQTT_DEV_CERT"   "$CERTS/client.crt"
    emit "MQTT_DEV_KEY"    "$CERTS/client.key"
} > "$OUT"

echo "Wrote $OUT"
wc -l "$OUT"
