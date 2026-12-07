#!/usr/bin/env python3
"""Stage 6: honest evaluation on held-out seasons.

Protocol: fit on 2021-2023, choose anything tunable on 2024 (dev), then refit
on 2021-2024 and report 2025 (test) once. Evaluates pre-race & in-race lap times,
pit loss, remaining-race time, and pit decisions (in `pitwall.decisions`).
"""
import json
import time

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import Ridge

from pitwall.config import DEV_YEARS, DRY, REPORT_DIR, TEST_YEARS, TRAIN_YEARS, finite
from pitwall.decisions import COMP_CODE, decisions_eval
from pitwall.pitstops import GREEN, pit_events
from pitwall.structural import IN_RACE
from pitwall.train import fit_bundle, load_features

PRE_NUM = ["year", "age", "fuel_kg", "lap_in_stint", "Stint", "TrackTemp", "AirTemp", "Humidity",
           "WindSpeed", "gap_ahead", "Position", "team_form", "driver_form", "prev_ref"]
PRE_CAT = ["circuit", "Team", "Driver", "Compound"]
RES_FEATS = ["h", "age", "comp", "lap_in_stint", "gap_ahead", "Position", "fuel_kg", "dtemp",
             "pitted_since", "n_obs", "k_frac", "L"]


def mae(a, b):
    m = np.isfinite(a) & np.isfinite(b)
    return float(np.mean(np.abs(a[m] - b[m])))


def rmse(a, b):
    m = np.isfinite(a) & np.isfinite(b)
    return float(np.sqrt(np.mean((a[m] - b[m]) ** 2)))


def _reg_metrics(y, p):
    return {"mae": mae(y, p), "rmse": rmse(y, p), "r2": float(1 - np.sum((y - p) ** 2) / np.sum((y - y.mean()) ** 2))}


def add_form(df):
    """Pre-race form: team/driver relative pace over the previous 4 races and previous circuit pace."""
    rep = df[df["rep"]].assign(rel=lambda x: x["LapTime"] / x["race_ref"])
    order = df.groupby("race_id")[["year", "round"]].first().sort_values(["year", "round"]).index
    pos = {r: i for i, r in enumerate(order)}
    out = df
    for col, name in (("Team", "team_form"), ("Driver", "driver_form")):
        g = rep.groupby(["race_id", col])["rel"].median().reset_index()
        g = g.assign(t=g["race_id"].map(pos)).sort_values("t")
        g[name] = g.groupby(col)["rel"].transform(lambda s: s.shift().rolling(4, 1).mean())
        out = out.merge(g[["race_id", col, name]], on=["race_id", col], how="left")
    ref = df.groupby("race_id").agg(circuit=("circuit", "first"), race_ref=("race_ref", "first")).reset_index()
    ref = ref.assign(t=ref["race_id"].map(pos)).sort_values("t")
    ref["prev_ref"] = ref.groupby("circuit")["race_ref"].shift()
    return out.merge(ref[["race_id", "prev_ref"]], on="race_id", how="left")


def prerace_base_model(model, rep_fit, half_life=1.0):
    """Ridge over fitted driver-race base paces on circuit + driver + team (recent seasons upweighted)."""
    info = rep_fit.groupby(["race_id", "Driver"])[["circuit", "Team", "year"]].first()
    fe = pd.Series({k[1]: v for k, v in model.coef.items() if k[0] == "fe"})
    info = info.loc[info.index.intersection(fe.index)]
    X = pd.get_dummies(info.reset_index()[["circuit", "Driver", "Team"]].astype(str))
    w = 0.5 ** ((info["year"].max() - info["year"]) / half_life)
    ridge = Ridge(alpha=0.3).fit(X, fe.loc[info.index].to_numpy(), sample_weight=w.to_numpy())

    def predict(rows):
        Xt = pd.get_dummies(rows[["circuit", "Driver", "Team"]].astype(str)).reindex(columns=X.columns, fill_value=0)
        return ridge.predict(Xt) + model.predict_global(rows)
    return predict


def prerace_eval(df, fit_years, eval_years, model):
    rep = add_form(df[df["rep"]])
    tr, te = rep[rep["year"].isin(fit_years)], rep[rep["year"].isin(eval_years)]
    y_te = te["LapTime"].to_numpy()
    out = {"prerace_structural": _reg_metrics(y_te, prerace_base_model(model, tr)(te))}

    cols = ["circuit", "Driver", "Compound"]
    Xtr = pd.get_dummies(tr[cols].astype(str)).assign(age=tr["age"], lap=tr["LapNumber"])
    Xte = pd.get_dummies(te[cols].astype(str)).reindex(columns=Xtr.columns[:-2], fill_value=0)
    Xte = Xte.assign(age=te["age"].values, lap=te["LapNumber"].values)
    out["old_pitwall_ridge"] = _reg_metrics(y_te, Ridge(alpha=1.0).fit(Xtr, tr["LapTime"]).predict(Xte))

    cats = {c: pd.Categorical(pd.concat([tr[c], te[c]]).astype(str)).categories for c in PRE_CAT}

    def enc(d):
        x = d[PRE_NUM].astype(float).copy()
        for c in PRE_CAT:
            x[c] = pd.Categorical(d[c].astype(str), categories=cats[c]).codes
        return x

    gb = HistGradientBoostingRegressor(max_iter=600, learning_rate=0.06, max_leaf_nodes=63,
                                       categorical_features=[len(PRE_NUM) + i for i in range(len(PRE_CAT))],
                                       random_state=0)
    gb.fit(enc(tr), tr["LapTime"])
    out["prerace_gbm"] = _reg_metrics(y_te, gb.predict(enc(te)))
    out["n_eval_laps"] = int(len(te))
    return out


def _inrace_linear(obs, tgt):
    """Baseline: Ridge fitted on this race's own laps (driver + compound + age_c + lap)."""
    def X(d):
        x = pd.get_dummies(d[["Driver", "Compound"]].astype(str))
        for c in DRY:
            x[f"age_{c}"] = d["age"].where(d["Compound"] == c, 0.0)
        x["lap"] = d["LapNumber"]
        return x
    Xo = X(obs)
    return Ridge(alpha=0.1).fit(Xo, obs["LapTime"]).predict(X(tgt).reindex(columns=Xo.columns, fill_value=0))


def inrace_predictions(df, model, races, step=5, min_obs=3):
    frames = []
    for rid in races:
        rep = df[(df["race_id"] == rid) & df["rep"]]
        if rep.empty:
            continue
        N = int(rep["race_laps"].iloc[0])
        for k in range(5, N - 1, step):
            obs, tgt = rep[rep["LapNumber"] <= k], rep[rep["LapNumber"] > k]
            counts = obs.groupby("Driver").size()
            tgt = tgt[tgt["Driver"].map(counts).fillna(0) >= min_obs]
            if len(obs) < 30 or tgt.empty:
                continue
            local = model.fit_local(obs, **IN_RACE)
            g = obs.groupby("Driver")["LapTime"]
            stint_k = obs.groupby("Driver")["Stint"].last()
            frames.append(pd.DataFrame({
                "race_id": rid, "year": tgt["year"].values, "k": k,
                "h": (tgt["LapNumber"] - k).values, "Driver": tgt["Driver"].values,
                "y": tgt["LapTime"].values,
                "structural": model.predict_with_local(tgt, local),
                "last_lap": tgt["Driver"].map(g.last()).values,
                "mean_last5": tgt["Driver"].map(g.apply(lambda s: s.tail(5).mean())).values,
                "inrace_linear": _inrace_linear(obs, tgt),
                "age": tgt["age"].values, "comp": tgt["Compound"].map(COMP_CODE).values,
                "lap_in_stint": tgt["lap_in_stint"].values, "gap_ahead": tgt["gap_ahead"].values,
                "Position": tgt["Position"].values, "fuel_kg": tgt["fuel_kg"].values,
                "dtemp": (tgt["TrackTemp"] - obs["TrackTemp"].mean()).values,
                "pitted_since": (tgt["Stint"].values > tgt["Driver"].map(stint_k).values).astype(float),
                "n_obs": tgt["Driver"].map(counts).values, "k_frac": k / N, "L": tgt["L"].values,
            }))
    return pd.concat(frames, ignore_index=True)


def horizon_table(pred, models):
    bins = [(1, 5), (6, 10), (11, 20), (21, 99)]
    out = {}
    for m in models:
        row = {"all": mae(pred["y"].values, pred[m].values)}
        for lo, hi in bins:
            sub = pred[pred["h"].between(lo, hi)]
            row[f"h{lo}-{hi}"] = mae(sub["y"].values, sub[m].values)
        row["rmse"] = rmse(pred["y"].values, pred[m].values)
        out[m] = row
    out["n_predictions"] = int(len(pred))
    return out


def inrace_eval(df, m_dev, m_test, rid):
    models = ["last_lap", "mean_last5", "inrace_linear", "structural"]
    booster = HistGradientBoostingRegressor(max_iter=300, learning_rate=0.05, max_leaf_nodes=31, random_state=0)
    p_tr = inrace_predictions(df, m_dev, rid(TRAIN_YEARS))
    p_dev = inrace_predictions(df, m_dev, rid(DEV_YEARS))
    booster.fit(p_tr[RES_FEATS], p_tr["y"] - p_tr["structural"])
    p_dev["structural+gbm"] = p_dev["structural"] + booster.predict(p_dev[RES_FEATS])
    dev = horizon_table(p_dev, models + ["structural+gbm"])
    # keep the booster only if it buys at least 1% on dev
    use_booster = dev["structural+gbm"]["all"] < 0.99 * dev["structural"]["all"]

    p_tr2 = inrace_predictions(df, m_test, rid(TRAIN_YEARS + DEV_YEARS))
    p_test = inrace_predictions(df, m_test, rid(TEST_YEARS))
    booster.fit(p_tr2[RES_FEATS], p_tr2["y"] - p_tr2["structural"])
    p_test["structural+gbm"] = p_test["structural"] + booster.predict(p_test[RES_FEATS])
    p_test.to_parquet(REPORT_DIR / "inrace_predictions_test.parquet")
    return {"dev": dev, "test": horizon_table(p_test, models + ["structural+gbm"]),
            "booster_selected_on_dev": bool(use_booster)}


def pitloss_eval(df, bundle, eval_years):
    ev = pit_events(df[df["year"].isin(eval_years)], bundle["model"])
    ev = ev[(ev["regime"] == GREEN) & ev["loss_green"].between(5, 80)]
    tab = bundle["tables"]["pit_loss"]
    pred = ev["circuit"].map(lambda c: tab.get(c, tab["_global"])["green"])
    keep = ev["loss_green"] < pred + 8           # slow stops are unforecastable
    return {"stops": int(keep.sum()),
            "mae_circuit_model": mae(ev["loss_green"][keep].values, pred[keep].values),
            "mae_constant_22s": mae(ev["loss_green"][keep].values, np.full(int(keep.sum()), 22.0)),
            "median_actual": float(ev["loss_green"][keep].median())}


def racetime_eval(df, bundle, eval_years, k=10):
    model, tab = bundle["model"], bundle["tables"]["pit_loss"]
    rows = []
    for rid, r in df[df["year"].isin(eval_years) & df["dry_race"]].groupby("race_id"):
        obs = r[r["rep"] & (r["LapNumber"] <= k)]
        if len(obs) < 50:
            continue
        local = model.fit_local(obs, **IN_RACE)
        pl = tab.get(r["circuit"].iloc[0], tab["_global"])["green"]
        finished = r["FinishStatus"].fillna("").str.match(r"Finished|\+")
        for drv, d in r[finished].groupby("Driver"):
            d = d[d["LapNumber"] > k].sort_values("LapNumber")
            seen = obs[obs["Driver"] == drv]
            if d.empty or seen.empty:
                continue
            racing = d["green"] & ~d["pit_in"] & ~d["pit_out"] & d["LapTime"].notna() & d["Compound"].isin(DRY)
            nxt = d.shift(-1)
            stop = d["pit_in"] & d["green"] & nxt["green"].fillna(False).astype(bool) & nxt["pit_out"].fillna(False).astype(bool)
            laps = d[racing | stop | stop.shift(fill_value=False)]
            if racing.sum() < 10:
                continue
            p = model.predict_with_local(laps.assign(gap1=seen["gap1"].mean(), gap2=seen["gap2"].mean()), local)
            rows.append((rid, drv, len(laps), int(stop.sum()), laps["LapTime"].sum(),
                         p.sum() + pl * stop.sum(), seen["LapTime"].mean() * len(laps) + 22.0 * stop.sum()))
    t = pd.DataFrame(rows, columns=["race_id", "Driver", "laps", "stops", "actual", "pred", "naive"])
    err, nerr = (t["pred"] - t["actual"]).abs(), (t["naive"] - t["actual"]).abs()
    return {"drivers": int(len(t)), "mean_laps": float(t["laps"].mean()),
            "mae_s": float(err.mean()), "median_ae_s": float(err.median()),
            "mape_pct": float((err / t["actual"]).mean() * 100),
            "naive_mae_s": float(nerr.mean()), "naive_mape_pct": float((nerr / t["actual"]).mean() * 100)}


def run():
    t0 = time.time()
    df = load_features()
    races = df.groupby("race_id")["year"].first()
    rid = lambda years: sorted(races[races.isin(years)].index)
    fit_dev, fit_test = list(TRAIN_YEARS), list(TRAIN_YEARS) + list(DEV_YEARS)

    print("[1/4] fitting dev and test bundles")
    b_dev = fit_bundle(df, fit_dev, verbose=False)
    b_test = fit_bundle(df, fit_test, n_boot=20, verbose=False)

    print("[2/4] lap-time prediction")
    prerace = {"dev": prerace_eval(df, fit_dev, DEV_YEARS, b_dev["model"]),
               "test": prerace_eval(df, fit_test, TEST_YEARS, b_test["model"])}
    inrace = inrace_eval(df, b_dev["model"], b_test["model"], rid)

    print("[3/4] pit loss and race-time simulation")
    pit_loss = {"dev": pitloss_eval(df, b_dev, DEV_YEARS), "test": pitloss_eval(df, b_test, TEST_YEARS)}
    race_time = {"dev": racetime_eval(df, b_dev, DEV_YEARS), "test": racetime_eval(df, b_test, TEST_YEARS)}

    print("[4/4] pit decision backtest (optimiser per lap; takes a few minutes)")
    decisions = decisions_eval(df, b_dev, b_test, rid)

    report = {
        "protocol": {"train": fit_dev, "dev": list(DEV_YEARS), "test": list(TEST_YEARS)},
        "structural_test_fit": b_test["model"].summary(),
        "prerace": prerace, "inrace": inrace,
        "pit_loss": pit_loss, "race_time": race_time, "decisions": decisions,
        "runtime_s": round(time.time() - t0, 1),
    }
    REPORT_DIR.mkdir(exist_ok=True)
    with open(REPORT_DIR / "metrics.json", "w") as fh:
        json.dump(finite(report), fh, indent=1, allow_nan=False)
    print(f"wrote reports/metrics.json in {report['runtime_s']} s")
    return report


if __name__ == "__main__":
    run()
