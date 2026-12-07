"""Stage 4: measured pit-stop time loss and per-circuit SC/VSC Markov chain.

Green pit loss = (in_lap + out_lap) - (expected_in + expected_out) from the structural model.
SC/VSC stops are measured by gap to the leader 3 laps later vs non-stopping cars from the same
gap (pooled across circuits as a fraction of green loss).
"""
import numpy as np
import pandas as pd

GREEN, SC, VSC = 0, 1, 2


def _bool(s):
    return s.fillna(False).astype(bool)


def pit_events(df, model):
    """One row per pit stop with its measured time loss."""
    d = df.sort_values(["race_id", "Driver", "LapNumber"]).reset_index(drop=True)
    nxt = d.groupby(["race_id", "Driver"]).shift(-1)
    ev = d[d["pit_in"] & _bool(nxt["pit_out"]) & d["LapTime"].notna() & nxt["LapTime"].notna()
           & (d["LapNumber"] > 1) & d["dry_race"] & ~d["red"] & ~_bool(nxt["red"])].copy()
    out = nxt.loc[ev.index].copy()
    for c in ("race_id", "circuit", "year", "Driver", "L", "race_laps"):
        out[c] = ev[c]
    ev["out_time"] = out["LapTime"].to_numpy()
    ev["next_compound"] = out["Compound"].to_numpy()

    exp_in, exp_out = np.full(len(ev), np.nan), np.full(len(ev), np.nan)
    rep = d[d["rep"]]
    for rid, idx in ev.groupby("race_id").groups.items():
        local = model.fit_local(rep[rep["race_id"] == rid])
        pos = ev.index.get_indexer(idx)
        exp_in[pos] = model.predict_with_local(ev.loc[idx].assign(gap1=0.0, gap2=0.0), local)
        exp_out[pos] = model.predict_with_local(out.loc[idx].assign(gap1=0.0, gap2=0.0, lap_in_stint=1), local)
    ev["loss_green"] = ev["LapTime"] + ev["out_time"] - exp_in - exp_out

    out_sc, out_vsc = _bool(out["sc"]), _bool(out["vsc"])
    ev["regime"] = np.select(
        [ev["sc"] & out_sc, ev["vsc"] & out_vsc, ~(ev["sc"] | ev["vsc"] | out_sc | out_vsc)],
        [SC, VSC, GREEN], default=-1,
    )
    ev["loss_gap"] = _gap_matched_loss(d, ev)
    ev["loss"] = np.where(ev["regime"] == GREEN, ev["loss_green"], ev["loss_gap"])
    cols = ["race_id", "year", "circuit", "Driver", "LapNumber", "Compound", "next_compound",
            "age", "regime", "loss", "loss_green", "loss_gap"]
    return ev[cols].reset_index(drop=True)


def _gap_matched_loss(d, ev, after=3):
    """Stopper's gap to leader `after` laps past in-lap minus matched non-stopping cars' gap."""
    lead = d.groupby(["race_id", "LapNumber"])["Time"].transform("min")
    gap = dict(zip(zip(d["race_id"], d["Driver"], d["LapNumber"]), (d["Time"] - lead).to_numpy()))
    drivers = d.groupby("race_id")["Driver"].unique().to_dict()
    stops = {r: g for r, g in d.loc[d["pit_in"] | d["pit_out"], ["race_id", "Driver", "LapNumber"]].groupby("race_id")}
    out = np.full(len(ev), np.nan)
    for i, (rid, drv, n) in enumerate(zip(ev["race_id"], ev["Driver"], ev["LapNumber"].astype(int))):
        a, b = n - 1, n + after
        g0, g1 = gap.get((rid, drv, a), np.nan), gap.get((rid, drv, b), np.nan)
        if not (np.isfinite(g0) and np.isfinite(g1)):
            continue
        st = stops.get(rid)
        busy = set(st.loc[st["LapNumber"].between(a - 1, b + 1), "Driver"]) if st is not None else set()
        ctrl = []
        for other in drivers[rid]:
            if other == drv or other in busy:
                continue
            c0, c1 = gap.get((rid, other, a), np.nan), gap.get((rid, other, b), np.nan)
            if np.isfinite(c0) and np.isfinite(c1):
                ctrl.append((c0, c1))
        if len(ctrl) >= 3:
            c = np.array(sorted(ctrl))
            out[i] = g1 - np.interp(g0, c[:, 0], c[:, 1])
    return out


def _robust(x):
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    if len(x) == 0:
        return np.nan, np.nan, 0
    x = x[x < np.median(x) + 8.0]       # drop slow stops / box penalties
    med = np.median(x)
    mad = 1.4826 * np.median(np.abs(x - med))
    return float(med), float(mad), len(x)


def pit_loss_table(events):
    """Per-circuit green pit loss (latest season with >=6 stops, else pooled) and SC/VSC ratios."""
    ev = events[np.isfinite(events["loss_green"]) & events["loss_green"].between(5, 80)]
    green = ev[ev["regime"] == GREEN]
    g_all, g_sd, _ = _robust(green["loss_green"])
    g_gap = _robust(green["loss_gap"])[0]

    ratios, table = {}, {}
    for regime, name in ((SC, "sc"), (VSC, "vsc")):
        sub = events[(events["regime"] == regime) & np.isfinite(events["loss_gap"])]
        ratios[name] = float(np.clip(np.median(sub["loss_gap"]) / g_gap, 0.0, 1.0)) if len(sub) else 0.5
        table["_n_" + name] = int(len(sub))
    for circ, g in green.groupby("circuit"):
        latest = g[g["year"] == g["year"].max()]
        med, mad, n = _robust((latest if len(latest) >= 6 else g)["loss_green"])
        table[circ] = {"green": med, "green_sd": mad if n > 3 else g_sd, "n_green": int(len(g)),
                       "sc_ratio": ratios["sc"], "vsc_ratio": ratios["vsc"]}
    table["_global"] = {"green": g_all, "green_sd": g_sd, "sc_ratio": ratios["sc"],
                        "vsc_ratio": ratios["vsc"], "n_green": int(len(green))}
    return table


def neutralisation_table(df, prior_laps=200):
    """Per-circuit Markov chain over {green, SC, VSC} lap states."""
    lap = (df[df["LapNumber"] >= 2].groupby(["race_id", "circuit", "LapNumber"])
           .agg(sc=("sc", "mean"), vsc=("vsc", "mean")).reset_index())
    lap["state"] = np.where(lap["sc"] > 0.5, SC, np.where(lap["vsc"] > 0.5, VSC, GREEN))
    lap["prev"] = lap.groupby("race_id")["state"].shift(fill_value=GREEN)
    at_risk = lap[lap["prev"] == GREEN]
    g_sc, g_vsc = (at_risk["state"] == SC).mean(), (at_risk["state"] == VSC).mean()

    def mean_len(state):
        return (lap["state"] == state).sum() / max(((lap["state"] == state) & (lap["prev"] != state)).sum(), 1)

    len_sc, len_vsc = mean_len(SC), mean_len(VSC)
    table = {"_global": {"p_sc": float(g_sc), "p_vsc": float(g_vsc),
                         "len_sc": float(len_sc), "len_vsc": float(len_vsc)}}
    for circ, g in at_risk.groupby("circuit"):
        n = len(g)
        table[circ] = {
            "p_sc": float(((g["state"] == SC).sum() + prior_laps * g_sc) / (n + prior_laps)),
            "p_vsc": float(((g["state"] == VSC).sum() + prior_laps * g_vsc) / (n + prior_laps)),
            "len_sc": float(len_sc), "len_vsc": float(len_vsc), "laps_at_risk": int(n),
        }
    return table


def transition_matrix(neut):
    p_sc, p_vsc = neut["p_sc"], neut["p_vsc"]
    q_sc = 1 - 1 / max(neut["len_sc"], 1.01)
    q_vsc = 1 - 1 / max(neut["len_vsc"], 1.01)
    return np.array([
        [1 - p_sc - p_vsc, p_sc, p_vsc],
        [1 - q_sc, q_sc, 0.0],
        [1 - q_vsc, 0.0, q_vsc],
    ])
