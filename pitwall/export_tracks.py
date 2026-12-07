#!/usr/bin/env python3
"""Circuit outlines for the web app, from FastF1 position telemetry in the local cache.

For each circuit: the fastest lap of its most recent cached race, rotated to the
official map orientation, normalised to a unit box and resampled to evenly
spaced points. Corner numbers come along when the cache has circuit info.
Writes web/public/data/tracks.json.
"""
import json

import fastf1
import numpy as np
import pandas as pd

from pitwall.config import CACHE_DIR, PITWALL_DATA, ROOT

fastf1.set_log_level("ERROR")
fastf1.Cache.enable_cache(str(CACHE_DIR))
fastf1.Cache.offline_mode(True)
OUT = ROOT / "web" / "public" / "data" / "tracks.json"
N_POINTS = 360
GRID = np.linspace(0, 1, N_POINTS)


def rotate(xy, deg):
    a = np.deg2rad(deg)
    R = np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]])
    return xy @ R.T


def resample(xy, z):
    seg = np.r_[0, np.cumsum(np.hypot(*np.diff(xy, axis=0).T))]
    t = np.linspace(0, seg[-1], N_POINTS)
    pts = np.c_[np.interp(t, seg, xy[:, 0]), np.interp(t, seg, xy[:, 1])]
    return pts, seg[-1], np.interp(t, seg, z)


def drs_zone(s, n_laps=60):
    """Where DRS opens per distance fraction, averaged over sampled green racing laps.
    The fastest lap is usually in clean air with DRS shut, so it cannot show zones alone."""
    laps = s.laps
    ok = ((laps["LapNumber"] > 3) & laps["PitInTime"].isna() & laps["PitOutTime"].isna()
          & (laps["TrackStatus"].astype(str) == "1"))
    laps = laps[ok]
    acc, used = np.zeros(N_POINTS), 0
    for _, lap in laps.iloc[::max(1, len(laps) // n_laps)].iterrows():
        try:
            cd = lap.get_car_data().add_distance()
        except Exception:
            continue
        d = cd["Distance"].to_numpy(float)
        if len(d) < 20 or d[-1] <= 0:
            continue
        acc += np.interp(GRID, d / d[-1], (cd["DRS"].to_numpy(float) >= 10).astype(float))
        used += 1
    return (acc / max(used, 1) >= 0.2).astype(int).tolist()


def lap_telemetry(lap):
    """Fastest-lap telemetry resampled to N_POINTS by distance fraction."""
    tel = lap.get_telemetry()
    d = tel["Distance"].to_numpy(float)
    keep = np.r_[True, np.diff(d) > 0]
    d = d[keep]
    f = (d - d[0]) / (d[-1] - d[0])
    ch = lambda col: np.interp(GRID, f, tel[col].to_numpy(float)[keep])
    secs = tel["Time"].dt.total_seconds().to_numpy(float)[keep]
    return {
        "driver": str(lap["Driver"]),
        "team": str(lap["Team"]),
        "lap_time": round(float(lap["LapTime"].total_seconds()), 3),
        "speed": np.round(ch("Speed")).astype(int).tolist(),
        "throttle": np.clip(np.round(ch("Throttle")), 0, 100).astype(int).tolist(),
        "brake": (ch("Brake") > 0.5).astype(int).tolist(),
        "gear": np.round(ch("nGear")).astype(int).tolist(),
        "rpm": np.round(ch("RPM") / 10).astype(int).tolist(),
        "drs": (ch("DRS") >= 10).astype(int).tolist(),
        "t": np.round(np.interp(GRID, f, secs - secs[0]), 3).tolist(),
    }


def outline(year, rnd):
    s = fastf1.get_session(year, rnd, "R")
    s.load(laps=True, telemetry=True, weather=False, messages=False)
    lap = s.laps.pick_quicklaps().pick_fastest()
    xyz = lap.get_pos_data()[["X", "Y", "Z"]].to_numpy(float)
    xyz = xyz[np.r_[True, np.any(np.diff(xyz[:, :2], axis=0) != 0, axis=1)]]
    xy = xyz[:, :2]
    rot, corners = 0.0, None
    try:
        ci = s.get_circuit_info()
        rot, corners = float(ci.rotation), ci.corners
    except Exception:
        pass
    if rot == 0.0:   # no circuit info cached: lay the track along its principal axis
        c = xy - xy.mean(0)
        evals, evecs = np.linalg.eigh(np.cov(c.T))
        major = evecs[:, np.argmax(evals)]
        rot = -np.rad2deg(np.arctan2(major[1], major[0]))
    pts, length, zr = resample(rotate(xy, rot), xyz[:, 2])
    lo, hi = pts.min(0), pts.max(0)
    scale = (hi - lo).max()
    norm = lambda p: ((p - lo) / scale).round(4)
    out = {
        "points": norm(pts).tolist(),
        "aspect": float((hi - lo)[1] / (hi - lo)[0]),
        "tel": lap_telemetry(lap),
        "drs_zone": drs_zone(s),
        "length_m": round(length / 10, 0),
        "race": f"{year}_{rnd:02d}",
        # FastF1 positions are in 1/10 m: one normalised unit is scale/10 metres
        "scale_m": round(float(scale) / 10, 1),
        "z": ((zr - zr.min()) / scale).round(5).tolist(),
    }
    if corners is not None and len(corners):
        c = norm(rotate(corners[["X", "Y"]].to_numpy(float), rot))
        out["corners"] = [
            {"n": f"{num}{let or ''}", "x": float(v[0]), "y": float(v[1])}
            for num, let, v in zip(corners["Number"], corners["Letter"], c)
        ]
    return out


def main():
    races = pd.read_parquet(PITWALL_DATA / "races.parquet").sort_values(["year", "round"])
    feats = pd.read_parquet(PITWALL_DATA / "laps_features.parquet", columns=["race_id", "dry_race"])
    dry = set(feats.loc[feats["dry_race"], "race_id"])
    tracks = {}
    for circ, g in races[races["race_id"].isin(dry)].groupby("circuit"):
        for _, r in g.iloc[::-1].iterrows():         # newest first, fall back to older
            try:
                t = outline(int(r["year"]), int(r["round"]))
                tracks[circ] = t
                print(f"{circ:<18} {r['race_id']} corners={len(t.get('corners', []))}", flush=True)
                break
            except Exception as exc:
                print(f"{circ}: {r['race_id']} failed ({exc})", flush=True)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(tracks, separators=(",", ":")))
    print(f"wrote {len(tracks)} tracks, {OUT.stat().st_size / 1024:.0f} KB")


if __name__ == "__main__":
    main()
