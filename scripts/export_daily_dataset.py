#!/usr/bin/env python3
"""Export one row per day (gas, electricity, outdoor temp, humidity) for ML.

Reads Home Assistant's long-term *hourly statistics* (kept forever, unlike the
10-day state history) straight from its SQLite DB on the Pi, read-only.

    python3 scripts/export_daily_dataset.py                  # ssh to the Pi, write data/daily_dataset.csv
    python3 scripts/export_daily_dataset.py --db copy.db     # use a local copy of the DB instead
    python3 scripts/export_daily_dataset.py -o out.csv --host ben@other-pi

Gas unit
--------
sensor.gas_meter is labelled m3 but holds cubic feet / 100, so it is converted
here (GAS_TO_M3). It is used rather than the correct sensor.gas_meter_m3 because
it has the full history; that one only starts on 2026-12-31.

Gas outages
-----------
sensor.gas_meter is a running total, so the *total* used across an outage is
exactly known (end-of-day reading after minus before) -- only its timing is
lost. During outages HA kept repeating the last value, which looks like "zero
gas used", so those days must never be trusted as measured. Each block in
GAS_OUTAGES is spread over its days in proportion to a line fitted (outdoor
temperature -> gas) on the days that were measured, then scaled so the days add
up to the known total. Those rows get gas_imputed=1: keep them out of any test
set, since the fill rule is learned from the real days.

Stdlib only (runs on the Pi's Python too).
"""
import argparse
import csv
import datetime as dt
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

REMOTE_DB = "/home/ben/homeassistant/home-assistant_v2.db"

# (first day, last day) inclusive. Sources: rtlamr/rtl_tcp journal + kernel USB log.
#   Oct 18-28  no gas rows at all (Docker rtlamr / USB resets, see CLAUDE.md)
#   Nov 8-11   dongle dropped off USB, DVB driver grabbed it (fixed Nov 11)
#   Nov 20-Dec 3  dongle flapped (usb error -71), rtl_tcp stuck (fixed Dec 3)
GAS_OUTAGES = [
    ("2026-10-18", "2026-10-28"),
    ("2026-11-08", "2026-11-11"),
    ("2026-11-20", "2026-12-03"),
]
HEATING_SEASON_START = "2026-10-28"  # fit the temp->gas line only from here on

HYDRO = "hydroqc:maison_hourly_consumption"
GAS = "sensor.gas_meter"
GAS_TO_M3 = 100 * 0.0283168466  # its unit is really 100 ft3, not m3
TEMP = [
    "sensor.air_conditioner_fd4038_air_conditioner_outdoor_temperature",
    "sensor.kitchen_carrier_cuisine_air_conditioner_outdoor_temperature",
]
HUMID = [
    "sensor.air_conditioner_fd4038_air_conditioner_indoor_humidity",
    "sensor.kitchen_carrier_cuisine_air_conditioner_indoor_humidity",
]


def dump(db_path):
    """Hourly statistics -> {statistic_id: [[local 'YYYY-MM-DD HH', mean, min, max, state], ...]}."""
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    out = {}
    for sid in [HYDRO, GAS] + TEMP + HUMID:
        rows = db.execute(
            """select s.start_ts, s.mean, s.min, s.max, s.state
               from statistics s join statistics_meta m on m.id = s.metadata_id
               where m.statistic_id = ? order by s.start_ts""", (sid,)).fetchall()
        out[sid] = [[dt.datetime.fromtimestamp(r[0]).strftime("%Y-%m-%d %H"), *r[1:]] for r in rows]
    return out


def fetch(args):
    if args.db:
        return dump(args.db)
    res = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", args.host, "python3", "-", "--dump-json", "--db", REMOTE_DB],
        stdin=open(__file__), capture_output=True, text=True)
    if res.returncode:
        sys.exit(f"ssh failed: {res.stderr.strip()}")
    return json.loads(res.stdout)


def daily_agg(rows, idx, fn):
    d = {}
    for r in rows:
        if r[idx] is not None:
            d.setdefault(r[0][:10], []).append(r[idx])
    return {k: fn(v) for k, v in d.items()}


def mean(v):
    return sum(v) / len(v)


def ols(xs, ys):
    n, mx, my = len(xs), mean(xs), mean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx if sxx else 0.0
    return my - b * mx, b


def build(stats):
    today = dt.date.today()
    hydro_by_day = {}
    for r in stats[HYDRO]:
        if r[4] is not None:
            hydro_by_day.setdefault(r[0][:10], []).append(r[4])

    def avg_over(sids, idx):
        per = [daily_agg(stats[s], idx, mean) for s in sids]
        days = set().union(*[p.keys() for p in per])
        return {d: mean([p[d] for p in per if d in p]) for d in days}

    def extreme(sids, idx, fn):
        per = [daily_agg(stats[s], idx, fn) for s in sids]
        days = set().union(*[p.keys() for p in per])
        return {d: fn([p[d] for p in per if d in p]) for d in days}

    t_mean, t_min, t_max = avg_over(TEMP, 1), extreme(TEMP, 2, min), extreme(TEMP, 3, max)
    h_mean = avg_over(HUMID, 1)

    gas_end = daily_agg(stats[GAS], 4, lambda v: v[-1] * GAS_TO_M3)  # last cumulative reading of each day
    first_gas = min(gas_end)
    all_days = sorted(set(hydro_by_day) | set(t_mean) | set(gas_end))
    start = dt.date.fromisoformat(all_days[0])
    days = [(start + dt.timedelta(i)).isoformat() for i in range((today - dt.timedelta(1) - start).days + 1)]

    # carry the cumulative reading across days with no row (outside outages that means "no change")
    carried, last = {}, None
    for d in days:
        if d in gas_end:
            last = gas_end[d]
        carried[d] = last if d >= first_gas else None

    outage_days = set()
    for a, b in GAS_OUTAGES:
        d = dt.date.fromisoformat(a)
        while d <= dt.date.fromisoformat(b):
            outage_days.add(d.isoformat())
            d += dt.timedelta(1)

    prev = {days[i]: carried[days[i - 1]] if i else None for i in range(len(days))}
    gas = {d: (round(carried[d] - prev[d], 2) if carried[d] is not None and prev[d] is not None else None)
           for d in days if d not in outage_days}
    imputed = {d: 0 for d in gas}

    # fit gas ~ outdoor temp on measured heating-season days
    pts = [(t_mean[d], gas[d]) for d in gas
           if d >= HEATING_SEASON_START and gas[d] is not None and d in t_mean]
    a, b = ols([p[0] for p in pts], [p[1] for p in pts])
    report = [f"fit on {len(pts)} measured days: gas = {a:.2f} + {b:.3f} * outdoorC"]
    for s, e in GAS_OUTAGES:
        block = [d for d in days if s <= d <= e]
        before = carried[(dt.date.fromisoformat(s) - dt.timedelta(1)).isoformat()]
        after = carried[e]
        total = round(after - before, 2)
        w = [max(a + b * t_mean.get(d, mean([p[0] for p in pts])), 0.05) for d in block]
        vals = [round(total * x / sum(w), 2) for x in w]
        vals[-1] = round(total - sum(vals[:-1]), 2)
        for d, v in zip(block, vals):
            gas[d], imputed[d] = v, 1
        report.append(f"outage {s}..{e}: {len(block)} days, {total} m3 spread ({min(vals)}..{max(vals)} per day)")

    rows = []
    for d in days:
        h = hydro_by_day.get(d, [])
        tm = t_mean.get(d)
        rows.append({
            "date": d,
            "weekday": dt.date.fromisoformat(d).weekday(),
            "gas_m3": gas.get(d),
            "gas_imputed": imputed.get(d) if gas.get(d) is not None else None,
            "kwh": round(sum(h), 2) if len(h) == 24 else None,
            "kwh_hours": len(h),
            "temp_mean": round(tm, 2) if tm is not None else None,
            "temp_min": round(t_min[d], 2) if d in t_min else None,
            "temp_max": round(t_max[d], 2) if d in t_max else None,
            "hdd18": round(max(18 - tm, 0), 2) if tm is not None else None,
            "humidity_mean": round(h_mean[d], 1) if d in h_mean else None,
        })
    return rows, report


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", help="local HA sqlite file (default: read it on the Pi over ssh)")
    ap.add_argument("--host", default="ben@192.168.1.23")
    ap.add_argument("-o", "--out", default=str(Path(__file__).resolve().parent.parent / "data" / "daily_dataset.csv"))
    ap.add_argument("--dump-json", action="store_true", help=argparse.SUPPRESS)  # remote helper mode
    args = ap.parse_args()
    if args.dump_json:
        json.dump(dump(args.db), sys.stdout)
        return
    rows, report = build(fetch(args))
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    full = [r for r in rows if r["gas_m3"] is not None and r["kwh"] is not None and r["temp_mean"] is not None]
    print(f"wrote {args.out}: {len(rows)} days ({rows[0]['date']} .. {rows[-1]['date']})")
    print(f"  complete rows (gas+kwh+temp): {len(full)}, of which gas imputed: {sum(r['gas_imputed'] for r in full)}")
    print("  " + "\n  ".join(report))


if __name__ == "__main__":
    main()
