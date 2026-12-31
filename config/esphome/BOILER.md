# Knight KBN081-286 weather compensation (ESP32 + GP8403 DAC, 0-10 V BMS input)

`boiler.yaml` makes an ESP32 set the Lochinvar Knight's supply-water setpoint from the outdoor
temperature (a heating curve). The Knight is **not** OpenTherm: it takes 0-10 V on its BMS input.

```
outdoor temp --(curve, on the ESP32)--> flow setpoint 40-80 C
   --> V = 2 + (T - 40) / 5, clamped 2-10 V --> GP8403 (DFR0971, I2C) --> Knight BMS IN  33+ / 34-
Knight RATE OUT 39+ / 40- (0-10 V) --> 33k / 10k divider + 100 nF --> GPIO34   (real firing rate)
```

| Setpoint | 40 C | 50 C | 60 C | 70 C | 80 C |
|---|---|---|---|---|---|
| BMS IN | 2 V | 4 V | 6 V | 8 V | 10 V |

The existing thermostat relay stays on **Demand 1 (R/W)**: it is the on/off call for heat. The ESP32
only decides how hot the boiler runs once it is in demand; the boiler's own controller does the
burner modulation.

## Knight installer settings this design assumes

BMS = ACTIVE, BMS Type = SETPOINT, BMS Thermostat Input = ACTIVE, ModBus = INACTIVE; volts min/max =
2 / 10; setpoint at min/max volts = 40 C / 80 C. The maximum may be lowered to suit the emitters
(then also lower `Flow max` in HA, and consider changing `bms_t_high` / the matching setting on the boiler
so the mapping stays consistent).

## Wiring

- **BMS IN 33+/34-** = GP8403 VOUT and GND. **RATE OUT 39+/40-** = divider input and GND.
- **Check continuity between terminals 34 and 40 BEFORE tying grounds together.** If they are the same
  ground, one common ground to the ESP32 and the DAC is enough. If they are not connected, do not
  join them through the ESP32 without understanding why.
- RATE OUT: 33k in series, 10k to ground, 100 nF across the 10k, junction to GPIO34. 10 V -> 2.33 V, so
  the 12 dB ADC range is fine. The firmware multiplies by 4.3.
- GP8403 (DFR0971): I2C `GPIO21` SDA / `GPIO22` SCL, address 0x58 (0x58-0x5F by jumper), output range
  10 V. DFRobot lists a 3.3-5 V supply and a 2.7-5 V I2C input-high level, so **power it from the ESP32's
  3V3 pin**: that keeps SDA/SCL at 3.3 V (the ESP32 pins are not 5 V tolerant). Full parts list, wiring
  table and bench-test order are in `BOARD.md`.
- Power the ESP32 from a 5 V / 1 A supply (Wi-Fi bursts reach 350-500 mA). The 15 V rail, LM358 and
  MOSFET from the earlier design are gone.
- Keep the signal cable short, shielded twisted pair, away from 120 V wiring, shield grounded at one end.
  Do not leave the ESP32 plugged into a PC by USB while it is wired to the boiler (ground loop): flash on
  the bench first.

## Behaviour (firmware)

- **At boot:** output 2 V (= 40 C, the lowest setpoint).
- **Normal:** curve from Home Assistant's `sensor.house_outdoor_temperature`, recalculated every 10 s. That
  sensor averages the two mini-split outdoor sensors and switches to the weather service when they are
  stuck or wrong (`config/homeassistant/packages/outdoor_temperature.yaml`, which must be installed first).
  A value outside -45..45 C counts as unknown.
- **`Flow min` set above `Flow max`:** `Flow max` wins.
- **No heartbeat from Home Assistant for more than 10 min, or outdoor temperature unknown:** a fixed
  **fallback temperature** (default 55 C, number `Fallback flow`, kept within `Flow min`..`Flow max`), not
  0 V. It survives reboots (stored in flash). The heartbeat is the two mini-splits' `uptime_days` sensors,
  which change every minute; one is enough. If those entities are renamed or disabled, or both
  mini-splits are offline, the board goes to fallback, even in manual mode.
- **Long Home Assistant outage:** the board keeps running on the fallback; it does not reboot
  (`reboot_timeout: 0s`).
- **Hung ESP32:** the ESP-IDF task/interrupt watchdogs reboot it; the output restarts at 2 V.
- **ESP32 or DAC unpowered:** the BMS input sees about 0 V. What the boiler does then is unknown (below).

## Unknown, test on site

1. **BMS IN input impedance and absolute maximum voltage:** not known. Look up in the manual before
   connecting; consider a series resistor and a 10-11 V clamp at the BMS IN terminals.
2. **Boiler behaviour at 0 V** (also what it sees if the ESP32 loses power): below the 2 V minimum it may ignore
   the signal, drop the setpoint, or stop the call. Test with a multimeter-checked 0 V and the boiler
   running, with someone watching, before relying on it.
3. **What the GP8403 outputs for the first moments after power-up** (before the firmware writes 2 V):
   measure it with a multimeter on the bench.

## Heating curve

```
flow = flow_min + (design_flow - flow_min) * r^(1/exponent) + shift     (clamped to flow_min..flow_max)
r    = (heating_off_outdoor - outdoor) / (heating_off_outdoor - design_outdoor)   (0..1)
```

Defaults are placeholders: 65 C at -20 C outdoor, 40 C at 16 C and above, straight line. Everything
is a number entity in HA, so tuning needs no re-flash. Check the maximum flow your emitters allow first.

- Rooms overshoot or the boiler short-cycles: lower the parallel shift or `design_flow`.
- Cold on the coldest days: raise `design_flow`. Cold in mild weather: raise the exponent (about 1.3 for radiators).
- Lower return temperature is better for a condensing boiler.
- The mini-splits hold 22 C; the boiler only tops up, so keep the thermostat on Demand 1 a little lower.

## First start-up

1. Bench: power the ESP32 + GP8403 alone, set "Weather compensation" off and "Manual flow" to each of
   40/60/80 C, and check 2 / 6 / 10 V on a multimeter. Enter the measured 100 % voltage in
   "DAC full-scale voltage".
2. Wire to the boiler (power off, a qualified technician if unsure), then check "Boiler RATE OUT
   voltage" against the boiler's display while it runs.
3. Turn weather compensation on and watch a full cold-day cycle.

## Secrets, flashing, adoption

Add `wifi_ssid`, `wifi_password`, `boiler_api_key` (32 random bytes, base64) and `boiler_ota_password` to
`/home/ben/esphome/secrets.yaml` on the Pi (currently an empty template). Copy `boiler.yaml` next to it
and flash from the ESPHome dashboard (first flash by USB), then adopt it in Home Assistant. It uses
ESPHome's native API (not MQTT); the curve runs on the ESP32, HA only provides the outdoor temperature.
