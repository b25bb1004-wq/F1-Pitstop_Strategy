#!/usr/bin/env python3
"""Stage 0: populate the local FastF1 cache for the given seasons (default: YEARS)."""
import sys
import time

import fastf1
from fastf1.exceptions import RateLimitExceededError

from pitwall.config import CACHE_DIR, YEARS

SESSIONS = (("Q", dict(laps=True, telemetry=False, weather=False, messages=False)),
            ("R", dict(laps=True, telemetry=True, weather=True, messages=False)))


def pull(years=YEARS):
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    fastf1.Cache.enable_cache(str(CACHE_DIR))
    for year in years:
        schedule = fastf1.get_event_schedule(year, include_testing=False)
        for rnd in map(int, schedule["RoundNumber"]):
            for kind, kw in SESSIONS:
                try:
                    fastf1.get_session(year, rnd, kind).load(**kw)
                    print(f"cached {year} R{rnd:02d} {kind}", flush=True)
                except RateLimitExceededError:
                    sys.exit("rate limit exceeded - stopping")
                except Exception as exc:
                    print(f"skip {year} R{rnd:02d} {kind}: {exc}")
            time.sleep(4)


if __name__ == "__main__":
    pull([int(y) for y in sys.argv[1:]] or YEARS)
