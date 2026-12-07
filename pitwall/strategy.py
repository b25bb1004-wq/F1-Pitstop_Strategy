"""Stage 5: stochastic DP race-strategy optimiser and "pit now?" decision.

State at start of lap n: (compound c, tyre age a, two-compound rule met f, track status s).
Backward induction minimises expected remaining race time under the circuit's green/SC/VSC
Markov chain, penalising any finish that has not used two dry compounds.
"""
import ctypes
from dataclasses import dataclass
import sys

import numpy as np

from pitwall.config import DRY, ROOT
from pitwall.pitstops import GREEN, SC, VSC, transition_matrix

BIG = 1e5
CLIFF = 0.05          # s per 90 s lap per (lap beyond observed stint length)^2
STATUS = {"green": GREEN, "sc": SC, "vsc": VSC}

# Effective SC stop cost (fraction of green), chosen on 2024 dev: pure time
# loss is ~10%, but track position lost under SC makes teams act as if it is ~50%.
DECISION = {"sc_ratio_eff": 0.5}


@dataclass
class RaceState:
    circuit: str
    lap: int                 # lap about to be driven; "pit now" = box at the end of it
    race_laps: int
    compound: str
    tyre_age: int            # laps already completed on the current set
    two_compounds: bool      # already used two dry compounds?
    status: str = "green"    # "green" | "sc" | "vsc" during this lap
    track_temp: float = 35.0
    L: float = None          # typical lap / 90 s; defaults to the circuit's history
    race_id: str = None
    local: dict = None       # race-local coefficients from Structural.fit_local


def lap_cost_table(model, tables, st, max_age):
    """T[c, age] for age 0..max_age, seconds relative to a fresh MEDIUM."""
    L = st.L or tables["circuit_L"].get(st.circuit, 1.0)
    ages = np.arange(max_age + 1)
    T = np.zeros((len(DRY), max_age + 1))
    for i, c in enumerate(DRY):
        curve = model.deg_curve(c, ages, circuit=st.circuit, track_temp=st.track_temp,
                                race_id=st.race_id, local=st.local)
        off = model.offset(c, circuit=st.circuit, race_id=st.race_id, local=st.local)
        cold = np.where(ages == 2, model.get("cold", c), 0.0)
        limit = tables["max_age"].get(f"{st.circuit}|{c}", tables["max_age"][f"_global|{c}"])
        cliff = CLIFF * np.maximum(ages - limit, 0) ** 2
        T[i] = L * (off + curve + cold + cliff)
    return T


def pit_losses(tables, circuit):
    p = tables["pit_loss"].get(circuit, tables["pit_loss"]["_global"])
    g = p["green"]
    return np.array([g, g * DECISION["sc_ratio_eff"], g * p["vsc_ratio"]])


_LIB = None
_F64_P = ctypes.POINTER(ctypes.c_double)
_I8_P = ctypes.POINTER(ctypes.c_int8)


def _core_lib():
    global _LIB
    if _LIB is None:
        name = ("pitwall_core.dll" if sys.platform == "win32" else
                "libpitwall_core.dylib" if sys.platform == "darwin" else "libpitwall_core.so")
        path = ROOT / "core" / "target" / "release" / name
        if not path.exists():
            raise FileNotFoundError(
                f"Pitwall Rust core library not found at {path}. "
                "Build it with: cargo build --release --manifest-path core/Cargo.toml"
            )
        lib = ctypes.CDLL(str(path))
        lib.solve.argtypes = [_F64_P, _F64_P, _F64_P, ctypes.c_size_t, ctypes.c_size_t, ctypes.c_size_t,
                              _F64_P, _I8_P, _F64_P, _F64_P]
        lib.solve.restype = None
        _LIB = lib
    return _LIB


def solve(T, pit_loss, P, n_from, N):
    """Backward induction. Returns (value at n_from, policy dict lap -> action array).
    action[c, a, f, s] = -1 to stay out, else the index of the compound to fit."""
    T = np.ascontiguousarray(T, dtype=np.float64)
    pit_loss = np.ascontiguousarray(pit_loss, dtype=np.float64)
    P = np.ascontiguousarray(P, dtype=np.float64)
    nc, A1 = T.shape
    n_from, N = int(n_from), int(N)
    n_laps = max(0, N - n_from + 1)
    V = np.empty((nc, A1, 2, 3), dtype=np.float64)
    actions = np.empty((n_laps, nc, A1, 2, 3), dtype=np.int8)
    stays = np.empty((n_laps, nc, A1, 2, 3), dtype=np.float64)
    pits = np.empty((n_laps, nc, A1, 2, 3), dtype=np.float64)
    _core_lib().solve(
        T.ctypes.data_as(_F64_P), pit_loss.ctypes.data_as(_F64_P), P.ctypes.data_as(_F64_P),
        nc, A1, n_laps,
        V.ctypes.data_as(_F64_P), actions.ctypes.data_as(_I8_P),
        stays.ctypes.data_as(_F64_P), pits.ctypes.data_as(_F64_P),
    )
    policy = {n_from + i: (actions[i], stays[i], pits[i]) for i in range(n_laps)}
    return V, policy


def decide(model, tables, st, samples=None):
    """Recommendation for one race state. `samples` are bootstrap models used
    for P(pit now is optimal)."""
    N = st.race_laps
    max_age = N + 45
    c = DRY.index(st.compound)
    a = int(min(max(st.tyre_age, 0), max_age))
    f = int(st.two_compounds)
    s = STATUS[st.status]
    PL = pit_losses(tables, st.circuit)
    P = transition_matrix(tables["neutral"].get(st.circuit, tables["neutral"]["_global"]))

    T = lap_cost_table(model, tables, st, max_age)
    _, policy = solve(T, PL, P, st.lap, N)
    action, stay, pit = policy[st.lap]
    gain = float(stay[c, a, f, s] - pit[c, a, f, s])
    act = int(action[c, a, f, s])

    p_pit = None
    if samples:
        votes = []
        for m in samples:
            Tm = lap_cost_table(m, tables, st, max_age)
            _, pol = solve(Tm, PL, P, st.lap, N)
            votes.append(pol[st.lap][0][c, a, f, s] >= 0)
        p_pit = float(np.mean(votes))

    return {
        "pit_now": act >= 0,
        "fit_compound": DRY[act] if act >= 0 else None,
        "gain_if_pit_now_s": round(gain, 2),
        "p_pit_now_optimal": p_pit,
        "pit_loss_s": dict(zip(("green", "sc", "vsc"), np.round(PL, 1).tolist())),
        "plan": plan(policy, T, PL, st.lap, N, c, a, f, s),
        "window": window(policy, st, T),
    }


def plan(policy, T, PL, n0, N, c, a, f, s):
    """Follow the optimal policy forward assuming green running after now."""
    stops, total = [], 0.0
    A = T.shape[1] - 1
    for n in range(n0, N + 1):
        act = int(policy[n][0][c, a, f, s])
        total += T[c, min(a + 1, A)]
        if act >= 0:
            total += PL[s]
            stops.append({"lap": n, "fit": DRY[act]})
            f = int(f or act != c)
            c, a = act, 0
        else:
            a = min(a + 1, A)
        s = GREEN
    return {"stops": stops, "remaining_tyre_cost_s": round(float(total), 1)}


def window(policy, st, T, horizon=12):
    """Expected remaining time if the stop happens k laps from now (k=0..horizon),
    relative to the best option: the classic pit-window curve."""
    N = st.race_laps
    c, a, f = DRY.index(st.compound), int(st.tyre_age), int(st.two_compounds)
    s = STATUS[st.status]
    rows = []
    A = T.shape[1] - 1
    for k in range(0, min(horizon, N - st.lap) + 1):
        n = st.lap + k
        drive = sum(T[c, min(a + j + 1, A)] for j in range(k))   # laps before the in-lap
        pit = policy[n][2]
        ss = s if k == 0 else GREEN
        rows.append((n, drive + pit[c, min(a + k, A), f, ss]))
    best = min(v for _, v in rows)
    return [{"lap": n, "delta_s": round(float(v - best), 2)} for n, v in rows]
