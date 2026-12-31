# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Management tooling for a Raspberry Pi 5 homelab at 81 Logan, Saint-Lambert: Home Assistant, Mosquitto MQTT, ESPHome-flashed mini-splits, an Énergir gas meter read via RTL-SDR, and a HydroQC electricity integration. The repo is split between infra config (`docker-compose.yml`, `config/`) deployed to the Pi, and a local Python CLI package (`homelab/`) for querying/monitoring those services from a dev machine.

This repo is developed from Windows/WSL and deployed to the Pi over SSH — it is not run directly on the dev machine except for the `homelab` CLI itself (which talks to the Pi's services over the network).

## Commands

```bash
# Deploy local changes to the Pi (rsync + pip install -e, from WSL/Windows)
./scripts/deploy.sh                  # defaults to ben@192.168.1.23
./scripts/deploy.sh ben@<other-host>

# Home Assistant automations (repo is source of truth)
./scripts/ha-automations.sh diff     # repo vs live file on the Pi
./scripts/ha-automations.sh push     # upload, validate, reload (needs HA_TOKEN)
./scripts/ha-automations.sh pull     # bring HA-UI edits back into the repo

# Daily ML dataset (gas, kWh, outdoor temp, humidity) from HA's long-term stats -> data/daily_dataset.csv (git-ignored)
# Gas outage days are filled from the known meter total and flagged gas_imputed=1 (see GAS_OUTAGES in the script)
python3 scripts/export_daily_dataset.py

# homelab CLI (run on the Pi, inside the venv deploy.sh creates)
source .venv/bin/activate
homelab status                       # service reachability table
homelab mqtt monitor [--topic/-t ...]
homelab mqtt gas-watch
homelab energy track [--block/--no-block]
homelab energy report --days 7
homelab ha status
homelab rtl diag [--container/-c] [--tail/-n] [--file/-f]

# Docker services on the Pi
docker compose up -d
docker compose logs -f <service>
docker compose restart <service>

# Lint (ruff is a dev dependency; no CI config exists yet)
ruff check .
```

There is no test suite yet (`pytest`/`pytest-asyncio` are declared as dev dependencies in `pyproject.toml` but no test files exist).

## Architecture

### Config and settings

All runtime config is centralized in `homelab/config.py` as pydantic-settings classes (`MQTTSettings`, `HomeAssistantSettings`, `RTLSDRSettings`, `MiniSplitSettings`, `HydroQCSettings`), composed into a single `settings` singleton. Every value has a hardcoded default (the actual Pi/device addresses) and can be overridden via env vars (see `.env.example` for the prefixes: `MQTT_`, `HA_`, `RTLSDR_`, `MINISPLIT_`, `HYDROQC_`) or a `.env` file. Import `from homelab.config import settings` rather than reading env vars directly.

### CLI structure

`homelab/cli/main.py` is a Typer app with sub-apps (`mqtt`, `energy`, `ha`, `rtl`) that lazily import from `homelab/services/*` inside each command function (keeps `homelab --help` fast). Each service module is independent and can be used as a library outside the CLI:

- `ha_client.py` — thin synchronous HA REST client (`get_state`/`set_state`/`call_service` plus convenience methods for mini-splits, HydroQC, gas).
- `mqtt_monitor.py` — generic MQTT listener (`listen()`) plus `GasMeterWatcher`, a stateful subscriber that accumulates gas readings.
- `energy_tracker.py` — combines `GasMeterWatcher` (MQTT, push) with periodic `HAClient` polls (REST, pull) into daily JSON summaries under `~/.homelab/energy/YYYY-MM-DD.json`.
- `rtlsdr_diag.py` — regex-based log analyzer for known RTL-SDR/rtlamr failure patterns, with a `KNOWN_FIXES` lookup table.

### ⚠️ Two gas-meter pipelines exist — only one is real

This is the most important thing to know before touching anything gas-meter related. There are **two separate, non-interoperable implementations** of "RTL-SDR → MQTT → Home Assistant" for the gas meter, and they use different MQTT topics and HA entity IDs:

| | Docker `rtlamr2mqtt` (NOT production) | Native systemd (production) |
|---|---|---|
| Where | `docker-compose.yml`'s `rtlamr` service (commented out) | `scripts/systemd/{rtl_tcp,rtlamr}.service` + `scripts/rtlamr_mqtt.py` on the Pi |
| Config | `config/rtlamr.yml` → `/home/ben/rtlamr/config.yml` | hardcoded in `scripts/rtlamr_mqtt.py` |
| MQTT topic | `rtlamr/energir_gas` | `homeassistant/sensor/gas_meter/state` |
| HA entity | `sensor.energir_gas_consumption` | `sensor.gas_meter` |
| Meter ID format | `1279204985` (10-digit) | `79204985` (8-digit) |

**The `homelab` Python package (`mqtt_monitor.py`'s `WATCHED_TOPICS`/`GasMeterWatcher`, `rtlsdr_diag.py`'s `docker logs rtlamr` calls, `ha_client.py`'s `get_gas_consumption()`) was written against the Docker pipeline, which was never actually deployed.** `homelab mqtt gas-watch`, `homelab energy track`, and `homelab rtl diag` will silently see nothing from the real gas meter, because they're listening on the wrong topic/container. If you're asked to fix or extend gas-meter tooling, either point it at the real topic/entity (right column above) or finish the Docker migration and decommission the systemd services — don't assume the existing code is wired to the live system.

The two pipelines also physically conflict: both want exclusive USB access to the single RTL-SDR dongle. Never run the Docker `rtlamr` container while `rtlamr.service`/`rtl_tcp.service` are enabled on the Pi (and vice versa) — confirmed by observation to cause USB resets and dropped decodes on whichever side loses the race.

### ⚠️ Gas units: use `sensor.gas_meter_m3`, not `sensor.gas_meter`

The meter counts **cubic feet** (checked against its dials on 2026-12-31). `sensor.gas_meter` is labelled m³ but holds ft³ / 100, so its values are 2.83 times too low. It is kept unchanged because correcting it would record a false jump of about 2,700 m³ in HA's statistics. `sensor.gas_meter_m3` (same script, `scripts/rtlamr_mqtt.py`) is in real m³ but only has history from 2026-12-31. `scripts/export_daily_dataset.py` converts the old sensor, so `gas_m3` in the dataset is real m³.

### RTL-SDR hardening (native pipeline)

Three pieces make the production gas pipeline survive dongle hiccups. `deploy.sh` rsyncs the watchdog script but installs none of them; the modprobe file needs sudo, the cron entry doesn't:

- `config/modprobe/blacklist-rtlsdr.conf` → `/etc/modprobe.d/`. Blacklists the kernel DVB-T driver (`dvb_usb_rtl28xxu` etc.). Without it, a USB re-enumeration lets the kernel grab the dongle and `rtl_tcp` is left with a dead handle (`rtlsdr_demod_read_reg failed with -4`), which caused a multi-day outage in Nov 2026. `rtl_tcp` never exits on that error, so systemd's `Restart=always` can't recover it.
- `scripts/rtl_watchdog.sh` (self-healing, no sudo). Every 2 min via the `ben` crontab on the Pi, it `kill -9`s `rtl_tcp` (systemd `Restart=always` brings it back; `rtlamr` follows) if `rtl_tcp` logs `failed with -4` or `rtlamr` logs no `Consumption:` line for 45 min. SIGKILL is required: `rtl_tcp` catches SIGTERM but stays blocked waiting for a client and never exits. A 5-min grace period after any `rtl_tcp` start prevents restart loops. Actions are logged to `/home/ben/rtl_watchdog.log`. Install (script must be at `~/homelab/scripts/`, which `deploy.sh` does): `(crontab -l 2>/dev/null | grep -v rtl_watchdog; echo "*/2 * * * * /home/ben/homelab/scripts/rtl_watchdog.sh >> /home/ben/rtl_watchdog.log 2>&1") | crontab -`. The watchdog can't fix the dongle itself: the Nov 20 2026 outage began with repeated USB disconnects (`device not accepting address, error -71`), which points at the dongle, cable or port — if it keeps recurring, try a powered USB hub or a different port/cable.
- `scripts/rtlamr_mqtt.py` prints with `flush=True`. Under systemd stdout is block-buffered, so without it the journal lags and the watchdog's log check can't be trusted.

Gas meter value only changes when gas is used, and HA doesn't bump `last_updated` for an unchanged value, so a flat `sensor.gas_meter` is normal — check the `rtlamr` journal for `Consumption:` lines to confirm the meter is actually being heard. The stopped Docker `rtlamr` container was removed; never start one while the systemd services are enabled.

### Boiler weather compensation (ESP32 → Knight 0-10 V BMS input, not yet built or flashed)

The gas boiler is a **Lochinvar Knight KBN081-286** (not OpenTherm). `config/esphome/boiler.yaml` (+ `BOILER.md`: wiring, installer settings, unknowns to test on site, tuning) is ESPHome firmware for an ESP32 that sets the boiler's supply-water setpoint from outdoor temperature (heating curve) through a GP8403 (DFR0971) I2C DAC on the BMS input (`V = 2 + (T - 40) / 5`, clamped 2-10 V; BMS IN terminals 33+/34-, RATE OUT 39+/40- read back on GPIO34 via a 33k/10k divider). The existing thermostat relay on Demand 1 still does the on/off call for heat. Boot output is 2 V; if HA is gone > 10 min or outdoor temp is unknown it uses a fixed fallback temperature (not 0 V). BMS IN impedance/abs max and what the boiler does at 0 V are **unknown** (test on site). Validated against the Pi's ESPHome (2026.12.3) with `esphome config`/`compile`; the Pi's `/home/ben/esphome/` only holds an empty `secrets.yaml`, so Wi-Fi/API/OTA secrets must be added before flashing. Its outdoor input is `sensor.house_outdoor_temperature` (HA native API), from the HA package `config/homeassistant/packages/outdoor_temperature.yaml` (copied by hand like `nest_heating.yaml`, then `template.reload`): the mini-split sensors, or `weather.forecast_home` when those are stuck for 3 h or more than 5 °C off. The bi-energy automation uses it too. `scripts/export_daily_dataset.py` produces the daily gas/kWh/outdoor-temp dataset for tuning.

### Deployment model

`scripts/deploy.sh` rsyncs the repo to `/home/ben/homelab` on the Pi and `pip install -e .` into a venv there. It does **not** deploy `docker-compose.yml`, the systemd unit files, or `scripts/rtlamr_mqtt.py` to their live locations (`/etc/systemd/system/`, `/home/ben/rtlamr_mqtt.py`) — those are tracked here for reference/history but must be copied into place and `systemctl daemon-reload`'d manually. The one exception: deploy.sh symlinks `config/rtlamr.yml` to `/home/ben/rtlamr/config.yml`, but only if that file doesn't already exist — it will not overwrite local edits made directly on the Pi, so the repo and the live file can silently drift (this has happened before; verify with `ssh <pi> cat /home/ben/rtlamr/config.yml` before assuming the repo copy is current).

Home Assistant's own config (`/home/ben/homeassistant`, mounted into the `homeassistant` container) is mostly not tracked here — it's managed through the HA UI/`.storage` on the Pi. **Exception: automations.** `config/homeassistant/automations.yaml` is the source of truth for `/home/ben/homeassistant/automations.yaml`. Edit the repo copy and run `./scripts/ha-automations.sh push` (backs up the live file, uploads, runs HA's config check, restores the backup on failure, then reloads automations via the API — needs `HA_TOKEN` in `.env`). If someone edits automations in the HA UI, the live file drifts; run `./scripts/ha-automations.sh diff` to detect it and `pull` to bring UI edits back into the repo. `deploy.sh` does not touch this file.

`config/homeassistant/packages/nest_heating.yaml` (daily gas heating hours and cycles from the Nest, for boiler curve tuning) is an HA package that neither `deploy.sh` nor `ha-automations.sh` deploys. Copy it to `/home/ben/homeassistant/packages/` by hand, add `homeassistant: packages: !include_dir_named packages` to the live `configuration.yaml`, and restart HA. The Nest's data has silently frozen for long stretches (Jul 4-17, Jul 24-Aug 2, Oct 6-28, Oct 30-Nov 11, and Nov 11-Dec 31 2026 at 20.3 °C; long-term stats just repeat the last value), so don't use `sensor.hallway_temperature` history from those periods; the `nest_data_alert` automation now watches for this.

`climate.hallway` / `sensor.hallway_temperature` report the Nest's **active room sensor**, not necessarily the hallway. As of 2026-12-31 that is Marie's office (coldest room, two outside walls, about 2.5 °C below the hallway thermostat), so Nest setpoints apply to that room. Google's API exposes neither the other room sensors, nor which one is active, nor the Nest schedule.
