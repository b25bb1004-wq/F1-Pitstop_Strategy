"""Pit-decision backtest, rival/field context, and pit-call imitation classifiers."""
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import average_precision_score, f1_score, precision_score, recall_score, roc_auc_score

from pitwall.config import DEV_YEARS, DRY, REPORT_DIR, TEST_YEARS, TRAIN_YEARS
from pitwall.pitstops import GREEN, SC, VSC, transition_matrix
from pitwall.strategy import RaceState, lap_cost_table, pit_losses, solve
from pitwall.structural import IN_RACE

COMP_CODE = {c: i for i, c in enumerate(DRY)}
RIVAL_COLS = ("ahead_stopped_prev", "behind_stopped_prev", "ahead_age_diff", "behind_age_diff",
              "mate_stopped_prev", "rejoin_positions_lost", "rejoin_gap", "field_stopped_frac")

# Pre-lap features only (lap n-1 or earlier), plus track status during lap n.
BASIC = ["age", "comp", "lap_frac", "laps_left", "stops_before", "two_compounds", "status",
         "position_prev", "gap_ahead_prev", "pit_loss", "race_laps", "TrackTemp"]
RIVALS = ["age_ratio", "cars_stopped_prev", "ahead_stopped_prev", "behind_stopped_prev",
          "ahead_age_diff", "behind_age_diff", "mate_stopped_prev", "rejoin_positions_lost",
          "rejoin_gap", "field_stopped_frac", "pace_drop", "gap_behind_prev"]
FIELD = ["field_age_diff", "stops_lag1", "stops_lag2", "stops_recent3", "near_stops2",
         "same_comp_frac_stopped"]
CONTEXT = BASIC + RIVALS + FIELD
HYBRID = CONTEXT + ["dp_gain", "dp_gain_pre", "dp_pit", "laps_to_plan", "plan_stops"]
LEAKY = BASIC + ["lap_delta_leaky"]


def _rival_context(r, pit_loss):
    """Pre-lap rival, rejoin and pace-drop context (all from lap n-1 or earlier)."""
    r = r.sort_values(["Driver", "LapNumber"])
    prev = r.groupby("Driver")[["Position", "Time", "age", "gap_ahead", "gap_behind"]].shift()
    stopped = r.groupby("LapNumber")["pit_in"].sum()
    who = dict(zip(zip(r["LapNumber"], r["Position"]), r["Driver"]))
    age_at = dict(zip(zip(r["Driver"], r["LapNumber"]), r["age"]))
    pitted = set(zip(r.loc[r["pit_in"], "Driver"], r.loc[r["pit_in"], "LapNumber"]))
    team_of = dict(zip(r["Driver"], r["Team"]))
    mates = {d: [o for o in team_of if o != d and team_of[o] == team_of[d]] for d in team_of}
    times = {n: np.sort(g.dropna().to_numpy()) for n, g in r.groupby("LapNumber")["Time"]}
    stops_now = r.groupby("LapNumber")["stops_before"].apply(lambda x: x.to_numpy())
    rows = []
    for drv, n, p, t, a, sb in zip(r["Driver"], r["LapNumber"], prev["Position"], prev["Time"],
                                   prev["age"], r["stops_before"]):
        side = [who.get((n - 1, p + off)) if np.isfinite(p) else None for off in (-1, 1)]
        s_stop = [float((o, n - 1) in pitted) if o else 0.0 for o in side]
        s_age = [age_at.get((o, n - 1)) if o else None for o in side]
        s_diff = [oa - a if oa is not None and np.isfinite(a) else 0.0 for oa in s_age]
        ts = times.get(n - 1)
        if ts is not None and np.isfinite(t) and len(ts) > 1:
            lost = float(np.searchsorted(ts, t + pit_loss) - np.searchsorted(ts, t, side="right"))
            gaps = np.abs(ts - (t + pit_loss))
            rgap = float(np.min(gaps[ts != t])) if (ts != t).any() else 99.0
        else:
            lost, rgap = np.nan, np.nan
        others = stops_now.get(n, np.array([]))
        mate = float(any((m, n - 1) in pitted for m in mates[drv]))
        frac = float(np.mean(others > sb)) if len(others) > 1 else 0.0
        rows.append((*s_stop, *s_diff, mate, lost, rgap, frac))
    lt = r["LapTime"].where(r["rep"]).groupby([r["Driver"], r["Stint"]])
    best = lt.transform(lambda x: x.shift().expanding().min())
    last3 = lt.transform(lambda x: x.shift().rolling(3, 1).mean())
    return pd.DataFrame(rows, index=r.index, columns=RIVAL_COLS).assign(
        cars_stopped_prev=r["LapNumber"].map(lambda n: stopped.get(n - 1, 0)).values,
        pace_drop=(last3 - best).values,
        gap_ahead_prev=prev["gap_ahead"].fillna(99.0).values,
        gap_behind_prev=prev["gap_behind"].fillna(99.0).values,
        position_prev=prev["Position"].values,
    )


def plan_features(pol, n, N, c, a, f, s, A):
    """Follow the optimal policy forward (green after now): laps to next stop and stops remaining."""
    c, a, f, s = c.copy(), a.copy(), f.copy(), s.copy()
    next_stop = np.full(len(c), 99.0)
    stops = np.zeros(len(c))
    for m in range(n, N + 1):
        act = pol[m][0][c, a, f, s]
        pit = act >= 0
        next_stop[pit & (next_stop == 99.0)] = m - n
        stops += pit
        f = np.where(pit & (act != c), 1, f)
        c = np.where(pit, act, c)
        a = np.where(pit, 0, np.minimum(a + 1, A))
        s = np.zeros_like(s)
    return next_stop, stops


def decision_rows(df, bundle, races, in_race=True, local_args=None, sc_ratio=None):
    """One row per (driver, lap) mid-stint state with the optimiser's call."""
    model, tables = bundle["model"], bundle["tables"]
    out = []
    for rid in races:
        r = df[df["race_id"] == rid]
        if not r["dry_race"].iloc[0]:
            continue
        N = int(r["race_laps"].iloc[0])
        circ, L = r["circuit"].iloc[0], float(r["L"].iloc[0])
        rep = r[r["rep"]]
        nxt_out = r.groupby("Driver")["pit_out"].shift(-1).fillna(False).astype(bool)
        r = r.assign(real_stop=r["pit_in"] & nxt_out, retire=r["pit_in"] & ~nxt_out)
        PL = pit_losses(tables, circ)
        r = r.join(_rival_context(r, PL[0]))
        if sc_ratio is not None:
            PL[SC] = PL[GREEN] * sc_ratio
        cand = r[(r["LapNumber"] >= 2) & (r["LapNumber"] <= N - 1) & ~r["pit_out"] & ~r["red"]
                 & r["Compound"].isin(DRY) & ~r["retire"]]
        P = transition_matrix(tables["neutral"].get(circ, tables["neutral"]["_global"]))
        temp = float(r["TrackTemp"].median())
        T_pre = lap_cost_table(model, tables, RaceState(circ, 2, N, "MEDIUM", 0, False, track_temp=temp, L=L), N + 45)
        _, pol_pre = solve(T_pre, PL, P, 2, N)
        for n, lap in cand.groupby("LapNumber"):
            n = int(n)
            if in_race:
                obs = rep[rep["LapNumber"] < n]
                local = model.fit_local(obs, **(local_args or IN_RACE)) if len(obs) >= 30 else {}
                st = RaceState(circ, n, N, "MEDIUM", 0, False, track_temp=temp, L=L, race_id=rid, local=local)
                _, pol = solve(lap_cost_table(model, tables, st, N + 45), PL, P, n, N)
            else:
                pol = pol_pre
            action, stay, pit = pol[n]
            _, stay0, pit0 = pol_pre[n]
            c = lap["Compound"].map(COMP_CODE).to_numpy()
            a = np.clip(lap["age"].to_numpy() - 1, 0, N + 44).astype(int)
            f = lap["two_compounds"].to_numpy().astype(int)
            s = np.where(lap["sc"], SC, np.where(lap["vsc"], VSC, GREEN))
            to_plan, n_plan = plan_features(pol, n, N, c, a, f, s, N + 45)
            out.append(pd.DataFrame({
                "race_id": rid, "year": lap["year"].values, "circuit": circ, "Driver": lap["Driver"].values,
                "lap": n, "Stint": lap["Stint"].values, "y": lap["real_stop"].values.astype(int),
                "dp_pit": (action[c, a, f, s] >= 0).astype(int),
                "dp_gain": stay[c, a, f, s] - pit[c, a, f, s],
                "dp_gain_pre": stay0[c, a, f, s] - pit0[c, a, f, s],
                "age": lap["age"].values, "comp": c, "lap_frac": n / N, "laps_left": N - n,
                "stops_before": lap["stops_before"].values, "two_compounds": f, "status": s,
                "position_prev": lap["position_prev"].values, "gap_ahead_prev": lap["gap_ahead_prev"].values,
                "pit_loss": PL[0], "race_laps": N, "TrackTemp": lap["TrackTemp"].values,
                "age_ratio": lap["age"].values / np.array([tables["max_age"].get(
                    f"{circ}|{x}", tables["max_age"][f"_global|{x}"]) for x in lap["Compound"]]),
                "laps_to_plan": to_plan, "plan_stops": n_plan,
                **{k: lap[k].values for k in RIVALS[1:]},
                # current-lap time vs previous lap: leaks the in-lap (known only after lap ends)
                "lap_delta_leaky": (lap["LapTime"] - lap.index.map(
                    lambda i: r["LapTime"].get(i - 1, np.nan))).values,
            }))
    return pd.concat(out, ignore_index=True)


def add_field_context(d):
    """Field-level context from earlier laps: relative tyre age, recent/nearby stops, compound share."""
    d = d.sort_values(["race_id", "lap", "Driver"]).copy()
    d["field_age_diff"] = d["age"] - d.groupby(["race_id", "lap"])["age"].transform("median")
    stops = d[d["y"] == 1].groupby(["race_id", "lap"]).size()
    for k in (1, 2, 3):
        d[f"stops_lag{k}"] = [stops.get((r, l - k), 0) for r, l in zip(d["race_id"], d["lap"])]
    d["stops_recent3"] = d["stops_lag1"] + d["stops_lag2"] + d["stops_lag3"]
    by = d[d["y"] == 1].groupby(["race_id", "lap"])["position_prev"].apply(list).to_dict()
    d["near_stops2"] = [sum(abs(q - p) <= 3 for k in (1, 2) for q in by.get((r, l - k), [])
                            if np.isfinite(q) and np.isfinite(p))
                        for r, l, p in zip(d["race_id"], d["lap"], d["position_prev"])]
    d["same_comp_frac_stopped"] = d.groupby(["race_id", "lap", "comp"])["stops_before"].transform(
        lambda x: (x > 0).mean())
    return d


def tolerant(rows, pred_col, k):
    """Precision/recall when a call within +-k laps of a real stop counts."""
    hit_r = hit_p = n_r = n_p = 0
    for _, g in rows.groupby(["race_id", "Driver"]):
        real = g.loc[g["y"] == 1, "lap"].to_numpy()
        call = g.loc[g[pred_col] == 1, "lap"].to_numpy()
        n_r += len(real)
        n_p += len(call)
        hit_r += sum(np.any(np.abs(call - x) <= k) for x in real)
        hit_p += sum(np.any(np.abs(real - x) <= k) for x in call)
    rec, prec = hit_r / max(n_r, 1), hit_p / max(n_p, 1)
    return {"precision": prec, "recall": rec, "f1": 2 * prec * rec / max(prec + rec, 1e-9)}


def first_call_error(rows, pred_col):
    """Per stint ending in a real stop: laps between first call and real stop (negative = early)."""
    errs = []
    for _, g in rows.groupby(["race_id", "Driver", "Stint"]):
        real = g.loc[g["y"] == 1, "lap"]
        if real.empty:
            continue
        calls = g.loc[g[pred_col] == 1, "lap"]
        errs.append(calls.min() - real.iloc[0] if len(calls) else np.inf)
    e = np.array(errs, float)
    return {"stints": int(len(e)), "never_called": float(np.mean(~np.isfinite(e))),
            "median_abs_laps": float(np.median(np.abs(e))),
            "within_2_laps": float(np.mean(np.abs(e) <= 2)), "within_5_laps": float(np.mean(np.abs(e) <= 5)),
            "median_signed_laps": float(np.median(e[np.isfinite(e)])) if np.isfinite(e).any() else np.nan}


def classify_metrics(rows, pred_col, prob_col=None):
    y, p = rows["y"].to_numpy(), rows[pred_col].to_numpy()
    out = {"precision": float(precision_score(y, p, zero_division=0)),
           "recall": float(recall_score(y, p, zero_division=0)),
           "f1": float(f1_score(y, p, zero_division=0))}
    if prob_col is not None:
        out["roc_auc"] = float(roc_auc_score(y, rows[prob_col]))
        out["average_precision"] = float(average_precision_score(y, rows[prob_col]))
    out["tol1"] = tolerant(rows, pred_col, 1)
    out["tol2"] = tolerant(rows, pred_col, 2)
    out["first_call"] = first_call_error(rows, pred_col)
    neutral = rows[rows["status"] != GREEN]
    if len(neutral):
        yn, pn = neutral["y"].to_numpy(), neutral[pred_col].to_numpy()
        tpr = (pn[yn == 1] == 1).mean() if (yn == 1).any() else np.nan
        tnr = (pn[yn == 0] == 0).mean() if (yn == 0).any() else np.nan
        out["sc_vsc_balanced_accuracy"] = float(np.nanmean([tpr, tnr]))
        out["sc_vsc_f1"] = float(f1_score(yn, pn, zero_division=0))
        out["sc_vsc_states"] = int(len(neutral))
        out["sc_vsc_stops"] = int(yn.sum())
    return out


def fit_classifier(train, feats):
    # chosen on dev by average precision among 3 configs (balanced / unbalanced / regularised)
    clf = HistGradientBoostingClassifier(max_iter=800, learning_rate=0.03, max_leaf_nodes=31,
                                         min_samples_leaf=40, l2_regularization=1.0, random_state=0)
    return clf.fit(train[feats], train["y"])


def best_threshold(y, prob):
    grid = np.linspace(0.05, 0.99, 95)
    return float(grid[int(np.argmax([f1_score(y, prob >= t, zero_division=0) for t in grid]))])


def decisions_eval(df, b_dev, b_test, rid):
    """Backtest the DP optimiser and pit-call classifiers on dev (2024) and test (2025)."""
    fit_test = list(TRAIN_YEARS) + list(DEV_YEARS)
    d_dev = add_field_context(decision_rows(df, b_dev, rid(TRAIN_YEARS + DEV_YEARS)))
    d_test = add_field_context(decision_rows(df, b_test, rid(TRAIN_YEARS + DEV_YEARS + TEST_YEARS)))
    d_test.to_parquet(REPORT_DIR / "decisions_test.parquet")
    dec = {}
    splits = (
        ("dev", d_dev[d_dev["year"].isin(TRAIN_YEARS)], d_dev[d_dev["year"].isin(DEV_YEARS)]),
        ("test", d_test[d_test["year"].isin(fit_test)], d_test[d_test["year"].isin(TEST_YEARS)]),
    )
    models = (("imitation_basic", BASIC), ("pit_call_model", CONTEXT),
              ("hybrid_optimiser_features", HYBRID), ("leaky_current_lap_time", LEAKY))
    for split, tr, ev in splits:
        ev = ev.copy()
        ev["dp_pit_pre"] = (ev["dp_gain_pre"] > 0).astype(int)
        res = {"states": int(len(ev)), "real_stops": int(ev["y"].sum()),
               "optimiser_in_race": classify_metrics(ev, "dp_pit"),
               "optimiser_pre_race_only": classify_metrics(ev, "dp_pit_pre")}
        for name, feats in models:
            clf = fit_classifier(tr, feats)
            prob = clf.predict_proba(ev[feats])[:, 1]
            if split == "dev":
                thr = best_threshold(ev["y"], prob)
                dec.setdefault("thresholds", {})[name] = thr
            else:
                thr = dec["thresholds"][name]
            ev[f"p_{name}"] = prob
            ev[f"c_{name}"] = (prob >= thr).astype(int)
            res[name] = classify_metrics(ev, f"c_{name}", f"p_{name}")
            res[name]["threshold"] = thr
        dec[split] = res
        if split == "test":
            ev.to_parquet(REPORT_DIR / "decisions_test_scored.parquet")
    return dec
