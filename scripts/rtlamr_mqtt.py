#!/usr/bin/env python3
import subprocess
import json
import paho.mqtt.client as mqtt

MQTT_HOST = "127.0.0.1"
MQTT_PORT = 1883
MQTT_USER = ""
MQTT_PASS = ""
METER_ID = "79204985"
M3_PER_FT3 = 0.0283168466  # the meter counts whole cubic feet

client = mqtt.Client()
if MQTT_USER:
    client.username_pw_set(MQTT_USER, MQTT_PASS)
client.connect(MQTT_HOST, MQTT_PORT)
client.loop_start()

# MQTT auto-discovery pour Home Assistant
# WRONG UNIT, kept only so its history stays continuous: the value is ft3 / 100,
# not m3 (real m3 = value * 2.83168). Use sensor.gas_meter_m3 below instead.
discovery = {
    "name": "Gas Meter",
    "state_topic": "homeassistant/sensor/gas_meter/state",
    "unit_of_measurement": "m³",
    "icon": "mdi:fire",
    "unique_id": "gas_meter_79204985",
    "device_class": "gas",
    "state_class": "total_increasing"
}
client.publish(
    "homeassistant/sensor/gas_meter/config",
    json.dumps(discovery),
    retain=True
)

# Real m3, checked against the meter's dials on 2026-12-31
discovery_m3 = {
    "name": "Gas Meter m³",
    "default_entity_id": "sensor.gas_meter_m3",
    "state_topic": "homeassistant/sensor/gas_meter_m3/state",
    "unit_of_measurement": "m³",
    "icon": "mdi:fire",
    "unique_id": "gas_meter_79204985_m3",
    "device_class": "gas",
    "state_class": "total_increasing"
}
client.publish(
    "homeassistant/sensor/gas_meter_m3/config",
    json.dumps(discovery_m3),
    retain=True
)

# Lance rtlamr et pipe le output
cmd = [
    "/home/ben/go/bin/rtlamr",
    "-centerfreq=915000000",
    "-symbollength=32",
    "-tunergainmode=true",
    "-tunergain=40",
    "-msgtype=scm+",
    "-filterid=" + METER_ID,
    "-format=json"
]

proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True)

print("Listening for meter", METER_ID, flush=True)
for line in proc.stdout:
    line = line.strip()
    if not line:
        continue
    try:
        data = json.loads(line)
        cubic_feet = data["Message"]["Consumption"]
        consumption = cubic_feet / 100
        m3 = round(cubic_feet * M3_PER_FT3, 3)
        # rtl_watchdog.sh looks for "Consumption:" in the journal
        print(f"Consumption: {cubic_feet} ft³ = {m3} m³", flush=True)
        client.publish(
            "homeassistant/sensor/gas_meter/state",
            str(consumption),
            retain=True,
        )
        client.publish(
            "homeassistant/sensor/gas_meter_m3/state",
            str(m3),
            retain=True,
        )
    except Exception as e:
        print("Skip:", line[:80], flush=True)
