#!/usr/bin/env python3
"""Stage 1: build the full race-lap and race-metadata tables from the local FastF1 cache.

Reloads every lap (including in/out and Safety Car laps), weather, results and qualifying
pace in offline mode. Writes data/pitwall/laps.parquet and data/pitwall/races.parquet.
"""
import fastf1
import pandas as pd

from pitwall.config import CACHE_DIR, PITWALL_DATA, YEARS, normalise_circuit

fastf1.set_log_level("ERROR")
fastf1.Cache.enable_cache(str(CACHE_DIR))
fastf1.Cache.offline_mode(True)


LAP_COLS = (
    "Driver", "Team", "LapNumber", "Stint", "LapTime", "Time", "LapStartTime",
    "PitInTime", "PitOutTime", "Compound", "TyreLife", "FreshTyre",
    "TrackStatus", "Position", "IsAccurate", "Deleted",
)
TIME_COLS = ("LapTime", "Time", "LapStartTime", "PitInTime", "PitOutTime")
WEATHER_COLS = ("AirTemp", "TrackTemp", "Humidity", "WindSpeed", "Rainfall")


def quali_best(year, rnd):
    """Each driver's best qualifying lap in seconds (empty dict if not cached)."""
    try:
        q = fastf1.get_session(year, rnd, "Q")
        q.load(laps=True, telemetry=False, weather=False, messages=False)
        best = q.laps.groupby("Driver")["LapTime"].min().dt.total_seconds()
        return best.dropna().to_dict()
    except Exception as exc:  # session missing from cache
        print(f"  no qualifying for {year} R{rnd}: {exc}")
        return {}


def load_race(year, rnd):
    s = fastf1.get_session(year, rnd, "R")
    s.load(laps=True, telemetry=False, weather=True, messages=False)
    laps = s.laps
    df = pd.DataFrame({c: laps[c].values for c in LAP_COLS})
    for c in TIME_COLS:
        df[c] = df[c].dt.total_seconds()
    df["TrackStatus"] = df["TrackStatus"].astype(str)

    # weather: latest reading at or before the start of each lap
    w = s.weather_data
    w = w[list(WEATHER_COLS)].assign(wt=w["Time"].dt.total_seconds()).sort_values("wt")
    df = pd.merge_asof(
        df.sort_values("LapStartTime"), w,
        left_on="LapStartTime", right_on="wt", direction="backward",
    ).drop(columns="wt")

    res = s.results.set_index("Abbreviation")
    df["FinishStatus"] = df["Driver"].map(res["Status"])
    df["ClassifiedPosition"] = df["Driver"].map(res["ClassifiedPosition"]).astype(str)
    df["GridPosition"] = df["Driver"].map(res["GridPosition"])

    q = quali_best(year, rnd)
    df["QualiBest"] = df["Driver"].map(q)

    event = s.event
    race = {
        "race_id": f"{year}_{rnd:02d}",
        "year": year,
        "round": rnd,
        "circuit": normalise_circuit(event["Location"]),
        "event_name": event["EventName"],
        "race_laps": int(df["LapNumber"].max()),
        "pole_time": min(q.values()) if q else float("nan"),
    }
    for k in ("race_id", "year", "round", "circuit", "race_laps"):
        df[k] = race[k]
    return df, race


def main():
    PITWALL_DATA.mkdir(parents=True, exist_ok=True)
    frames, races = [], []
    for year in YEARS:
        schedule = fastf1.get_event_schedule(year, include_testing=False)
        for rnd in map(int, schedule["RoundNumber"]):
            try:
                df, race = load_race(year, rnd)
            except Exception as exc:
                print(f"skip {year} R{rnd}: {exc}")
                continue
            frames.append(df)
            races.append(race)
            print(f"{race['race_id']} {race['circuit']:<18} laps={len(df):5d} "
                  f"quali={'y' if pd.notna(race['pole_time']) else 'n'}", flush=True)
    laps = pd.concat(frames, ignore_index=True)
    laps.to_parquet(PITWALL_DATA / "laps.parquet", index=False)
    (PITWALL_DATA / "laps_features.parquet").unlink(missing_ok=True)   # rebuilt on next load
    pd.DataFrame(races).to_parquet(PITWALL_DATA / "races.parquet", index=False)
    print(f"wrote {len(laps)} laps from {len(races)} races")


if __name__ == "__main__":
    main()
