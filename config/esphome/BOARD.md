# Building the boiler board (ESP32 + GP8403 DAC + RATE OUT divider)

Companion to `boiler.yaml` / `BOILER.md`. This is a small low-voltage board (5 V in, signals 0-10 V
out). **The boiler connection is the only part that touches the Knight; do all bench steps first.**
Work with the boiler's power off when connecting, and ask a qualified technician if you are unsure.

## Block diagram

```
 5 V / 1 A USB adapter
        |
   [ESP32 DevKit] --3V3--> [DFR0971 GP8403 DAC] --VOUT0--(R 100 ohm)--> Knight BMS IN  33+
        |  GPIO21 SDA ---------->  SDA                                   Knight          34-  (BMS GND)
        |  GPIO22 SCL ---------->  SCL
        |  GND ----------------->  GND  -------------------------------- 34-
        |
        |  GPIO34 <---+--(1 k)--- node ---[33 k]--- Knight RATE OUT  39+
        |             |             |
        |        (BAT54 to 3V3)   [10 k] || [100 nF]
        |  GND ------------------- GND  ----------------------------- 40-  (RATE GND)
```

Optional parts are in parentheses. Tie the grounds only after the continuity check below.

## Parts list

| Qty | Part | Notes |
|---|---|---|
| 1 | ESP32 DevKit (ESP32-WROOM-32, 38-pin "esp32dev") | The firmware config targets `esp32dev`. |
| 1 | DFRobot DFR0971 (GP8403, 2-ch I2C 0-10 V DAC) | 3.3-5 V supply, <4 mA, short-circuit protected, address by DIP switch (default 0x58). |
| 1 | Resistor 33 kΩ, 1 % metal film (0.1 % better) | RATE OUT divider, top. |
| 1 | Resistor 10 kΩ, 1 % metal film | RATE OUT divider, bottom. |
| 1 | Capacitor 100 nF (film or X7R ceramic) | Across the 10 k. |
| 1 | Resistor 100 Ω | Optional, in series with BMS IN: protects the DAC output and the boiler input from faults. Its drop is small for a load ≥ 10 kΩ. |
| 1 | Resistor 1 kΩ + Schottky diode (BAT54 or similar) | Optional: GPIO34 input protection (diode from the node to 3V3). |
| 1 | 5 V / 1 A USB power supply (mains plug-in, not from the boiler) | The ESP32 draws 350-500 mA peaks on Wi-Fi bursts. |
| 1 | Screw-terminal breakout for the DevKit, or perfboard + screw terminals | Avoid loose jumper wires in the final build. |
| - | Enclosure, cable glands, strain relief, ferrules for the boiler terminals | Plastic box; room to keep the board away from 120 V wiring. |
| ~5 m | Shielded twisted-pair cable (2 pairs, 22 AWG) | One pair BMS IN 33/34, one pair RATE OUT 39/40. Shield grounded at one end only. |
| 1 | Multimeter | Required for the bench tests. |
| 1 | Adjustable DC supply or 9 V battery + 10 k pot | To fake a 0-10 V RATE OUT on the bench. |

## Wiring table

| From | To |
|---|---|
| ESP32 5 V (USB) | from the 5 V adapter |
| ESP32 3V3 | DFR0971 `+` (VCC) |
| ESP32 GND | DFR0971 `-` (GND) |
| ESP32 GPIO21 | DFR0971 SDA |
| ESP32 GPIO22 | DFR0971 SCL |
| DFR0971 VOUT0 | (100 Ω) -> Knight terminal **33 (BMS IN +)** |
| DFR0971 GND | Knight terminal **34 (BMS IN -)** |
| Knight terminal **39 (RATE OUT +)** | 33 kΩ -> node |
| node | 10 kΩ to GND, 100 nF to GND, (1 kΩ ->) GPIO34 |
| Knight terminal **40 (RATE OUT -)** | GND |

Check the DFR0971 silkscreen for the real pin names (it uses Gravity labels), and confirm the DIP
switch gives address 0x58 (see the DFRobot wiki).

## Before tying any grounds to the Knight

1. Boiler off. With a multimeter in continuity mode, test between terminals **34 and 40**.
2. Same ground (beeps): one common ground to the board is fine.
3. Not connected: do **not** join them through the board until you understand why (it would tie two
   references together). Ask the technician / read the manual.
4. Never power the board from the boiler's supply unless the manual says it is intended for that.

## Build and bench-test order (do not skip steps)

1. **Flash first, on the bench.** Add the secrets (`wifi_ssid`, `wifi_password`, `boiler_api_key`,
   `boiler_ota_password`), install `boiler.yaml` in ESPHome, flash by USB, adopt in Home Assistant. Then
   unplug USB from the PC for the rest (no PC connected while wired to the boiler).
2. **DAC only.** Wire ESP32 + DFR0971, nothing on the outputs. Turn "Weather compensation" off and set "Manual
   flow" to 40, 60, 80 °C. Expected at VOUT0 (relative to GND): about **2 V, 6 V, 10 V**. At 100 %, enter the
   real voltage in "DAC full-scale voltage". Also watch VOUT0 as you power-cycle: note what it does in the
   first second (unknown, see BOILER.md).
3. **RATE OUT divider.** Build the 33 k/10 k/100 nF network. Feed 2 V, 5 V and 10 V from the adjustable
   supply (or battery + pot). Home Assistant's "Boiler RATE OUT voltage" should read the same within about
   ±0.1-0.2 V. The pin at 10 V should be about 2.33 V; confirm with the multimeter before connecting GPIO34 for the first time.
4. **Failsafe test.** Cut Wi-Fi (or block the ESP32 in the router). After about 10 minutes the output should move to the
   fallback temperature's voltage (55 °C by default: 5 V), and "Boiler using fallback temperature" turns on.
5. **Enclosure.** Mount, label the terminals (33+/34-, 39+/40-), strain-relief the cables.
6. **At the boiler (power off):** set the Knight installer menu as in `BOILER.md`, run the cables, do the 34-40
   continuity check, connect GND first, then the signals.
7. **First run:** with someone watching the boiler, call for heat with the Demand 1 relay. Watch the boiler's
   setpoint follow the board's voltage and "Boiler RATE OUT voltage" follow the display.
8. **Test what the boiler does at 0 V** (and with the board unpowered) before depending on the failsafe, and note
   the result in `BOILER.md`.

## Don't

- Don't connect the board to USB on a PC while it is wired to the boiler (ground loop).
- Don't power the board from the boiler's terminals, or from anything you haven't measured.
- Don't run the signal cable alongside 120 V wiring.
- Don't increase `Flow max` past what the emitters allow.
