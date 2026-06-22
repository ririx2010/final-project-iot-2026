#!/bin/bash

# Final Project: Smart Grid AIoT - Master Orchestrator
# RIYADI (H2A025002)

# Colors for output
GREEN='\033[0;32m'
BLUE='\033[0;34m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m' # No Color

echo -e "${BLUE}================================================================${NC}"
echo -e "${BLUE}     SMART GRID AIoT FINAL PROJECT - MASTER ORCHESTRATOR       ${NC}"
echo -e "${BLUE}     Student: RIYADI | NIM: H2A025002                          ${NC}"
echo -e "${BLUE}================================================================${NC}"

# 1. Start Cloud Infrastructure
echo -e "\n${YELLOW}[1/4] Starting Cloud Infrastructure (Docker)...${NC}"
cd cloud
docker-compose up -d --build

if [ $? -ne 0 ]; then
    echo -e "${RED}Error: Failed to start Docker containers.${NC}"
    exit 1
fi

echo -e "${GREEN}Cloud containers are up!${NC}"

# 2. Wait for Services to be Ready
echo -e "\n${YELLOW}[2/4] Waiting for InfluxDB & Kafka to initialize...${NC}"
# Simple wait loop for InfluxDB
until curl -s http://localhost:18086/health > /dev/null; do
  echo -n "."
  sleep 2
done
echo -e "\n${GREEN}Services are ready!${NC}"

# 3. Open Dashboard (Linux/Mac)
echo -e "\n${YELLOW}[3/4] Opening Web Dashboard...${NC}"
URL="http://localhost:18000"
echo -e "Access dashboard at: ${BLUE}$URL${NC}"

# Attempt to open browser automatically
if command -v xdg-open > /dev/null; then
    xdg-open $URL
elif command -v open > /dev/null; then
    open $URL
fi

# 4. Start Mass Home Simulation (100 virtual homes, background)
echo -e "\n${YELLOW}[4/4] Starting Mass Home Simulation (${NUM_HOMES:-100} homes, background)...${NC}"
cd ../scripts
pip install -q paho-mqtt 2>/dev/null || true
export MQTT_BROKER="${MQTT_BROKER:-localhost}"
export MQTT_PORT="${MQTT_PORT:-11883}"
export NUM_HOMES="${NUM_HOMES:-100}"
export HOME_PREFIX="${HOME_PREFIX:-H2A025002_Sim}"
bash ./start_fleet.sh
echo -e "${GREEN}Fleet running. Dashboard: ${BLUE}http://localhost:18000${NC}"
echo -e "${BLUE}Press Ctrl+C to stop Docker (fleet PID in scripts/fleet_simulator.pid).${NC}"

# Keep orchestrator alive until Ctrl+C (fleet runs in background)
while true; do sleep 60; done

# Cleanup on exit
function cleanup {
    echo -e "\n\n${YELLOW}Cleaning up...${NC}"
    if [[ -f ../scripts/fleet_simulator.pid ]]; then
        kill "$(cat ../scripts/fleet_simulator.pid)" 2>/dev/null || true
        rm -f ../scripts/fleet_simulator.pid
    fi
    cd ../cloud
    docker-compose down
    echo -e "${GREEN}Done. Goodbye!${NC}"
}

trap cleanup EXIT
