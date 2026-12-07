/* Pitwall strategy core (ES module): calls the Rust WebAssembly solver (web/public/core.wasm).
 * Call and await initCore() before calling solve() or decide(). */
const GREEN = 0, SC = 1, VSC = 2;

let wasm = null;
let initPromise = null;

function initCore(wasmUrl = undefined) {
  if (wasm) return Promise.resolve();
  if (!initPromise) {
    initPromise = (async () => {
      let bytes;
      if (typeof process !== "undefined" && process.versions?.node) {
        const fsMod = "node:fs/promises";
        const urlMod = "node:url";
        const pathMod = "node:path";
        const [{ readFile }, { fileURLToPath }, { dirname, resolve }] = await Promise.all([
          import(/* @vite-ignore */ fsMod),
          import(/* @vite-ignore */ urlMod),
          import(/* @vite-ignore */ pathMod),
        ]);
        const wasmPath = wasmUrl || resolve(dirname(fileURLToPath(import.meta.url)), "..", "..", "public", "core.wasm");
        bytes = await readFile(wasmPath);
      } else {
        const base = (import.meta.env && import.meta.env.BASE_URL) || "/";
        const url = wasmUrl || `${base}core.wasm`;
        const res = await fetch(url);
        if (!res.ok) throw new Error(`Failed to load ${url}: HTTP ${res.status}`);
        bytes = await res.arrayBuffer();
      }
      const { instance } = await WebAssembly.instantiate(bytes);
      wasm = instance.exports;
    })().catch((err) => {
      initPromise = null;
      throw err;
    });
  }
  return initPromise;
}

function isCoreReady() {
  return wasm !== null;
}

function lapCostTable(model, circ, temp, maxAge, boot) {
  const C = model.circuits[circ];
  const phys = boot ? boot.physics : model.physics;
  const T = [];
  model.compounds.forEach((c) => {
    const p = phys[c];
    const dc = boot ? (boot.deg_circ[circ + "|" + c] || 0) : (C.deg_circ[c] || 0);
    const oc = boot ? (boot.off_circ[circ + "|" + c] || 0) : (C.off_circ[c] || 0);
    const slope = p.temp * (temp - 35) / 10 + dc;
    const off = p.offset + oc;
    const limit = C.max_age[c];
    const row = new Float64Array(maxAge + 1);
    for (let a = 0; a <= maxAge; a++) {
      let curve = 0;
      for (let j = 0; j < p.knots.length; j++) curve += Math.max(a - p.knots[j], 0) * p.spline[j];
      const cold = a === 2 ? p.cold : 0;
      const cliff = model.cliff * Math.pow(Math.max(a - limit, 0), 2);
      row[a] = C.L * (off + curve + slope * a + cold + cliff);
    }
    T.push(row);
  });
  return T;
}

function pitLosses(model, circ) {
  const C = model.circuits[circ];
  return [C.pit_green, C.pit_green * model.sc_ratio_eff, C.pit_green * C.pit_vsc_ratio];
}

function solve(T, PL, P, nFrom, N) {
  if (!wasm) throw new Error("Pitwall WASM core not initialized; await initCore() first.");
  const nc = T.length, A1 = nc ? T[0].length : 0, A = A1 - 1;
  const size = nc * A1 * 6;
  const id = (c, a, f, s) => ((c * A1 + a) * 2 + f) * 3 + s;
  const nLaps = Math.max(0, N - nFrom + 1);
  const total = nLaps * size;

  const tBytes = nc * A1 * 8;
  const plBytes = 3 * 8;
  const pBytes = 9 * 8;
  const vBytes = size * 8;
  const actBytes = total;
  const valBytes = total * 8;

  let tPtr = 0, plPtr = 0, pPtr = 0, vPtr = 0, actPtr = 0, stayPtr = 0, pitPtr = 0;
  try {
    tPtr = wasm.alloc(tBytes);
    plPtr = wasm.alloc(plBytes);
    pPtr = wasm.alloc(pBytes);
    vPtr = wasm.alloc(vBytes);
    actPtr = wasm.alloc(actBytes);
    stayPtr = wasm.alloc(valBytes);
    pitPtr = wasm.alloc(valBytes);

    const inBuf = wasm.memory.buffer;
    if (nc * A1 > 0) {
      const tView = new Float64Array(inBuf, tPtr, nc * A1);
      for (let c = 0; c < nc; c++) tView.set(T[c], c * A1);
    }
    new Float64Array(inBuf, plPtr, 3).set(PL);
    const pView = new Float64Array(inBuf, pPtr, 9);
    for (let s = 0; s < 3; s++) pView.set(P[s], s * 3);

    wasm.solve(tPtr, plPtr, pPtr, nc, A1, nLaps, vPtr, actPtr, stayPtr, pitPtr);

    const policy = {};
    if (nLaps > 0 && size > 0) {
      const outBuf = wasm.memory.buffer;
      const allAct = new Int8Array(outBuf, actPtr, total).slice();
      const allStay = new Float64Array(outBuf, stayPtr, total).slice();
      const allPit = new Float64Array(outBuf, pitPtr, total).slice();
      for (let i = 0; i < nLaps; i++) {
        const off = i * size;
        policy[nFrom + i] = {
          action: allAct.subarray(off, off + size),
          stay: allStay.subarray(off, off + size),
          pit: allPit.subarray(off, off + size),
        };
      }
    }
    return { policy, id, A };
  } finally {
    wasm.dealloc(tPtr, tBytes);
    wasm.dealloc(plPtr, plBytes);
    wasm.dealloc(pPtr, pBytes);
    wasm.dealloc(vPtr, vBytes);
    wasm.dealloc(actPtr, actBytes);
    wasm.dealloc(stayPtr, valBytes);
    wasm.dealloc(pitPtr, valBytes);
  }
}

function decide(model, st, opts) {
  opts = opts || {};
  const C = model.circuits[st.circuit];
  const N = st.raceLaps, maxAge = N + 45;
  const c = model.compounds.indexOf(st.compound);
  const a = Math.min(Math.max(st.tyreAge, 0), maxAge);
  const f = st.twoCompounds ? 1 : 0;
  const s = { green: GREEN, sc: SC, vsc: VSC }[st.status];
  const temp = st.trackTemp == null ? C.temp : st.trackTemp;
  const PL = pitLosses(model, st.circuit);
  const T = lapCostTable(model, st.circuit, temp, maxAge, null);
  const { policy, id, A } = solve(T, PL, C.P, st.lap, N);
  const k = id(c, a, f, s);
  const pol = policy[st.lap];
  const act = pol.action[k];
  const result = {
    pitNow: act >= 0, fit: act >= 0 ? model.compounds[act] : null,
    gain: pol.stay[k] - pol.pit[k], pitLoss: PL, T,
    plan: plan(policy, id, T, PL, st.lap, N, c, a, f, s, model.compounds, A),
    window: windowCurve(policy, id, T, st.lap, N, c, a, f, s, A),
  };
  if (opts.bootstrap && model.boots.length) {
    result.pPit = bootstrapVote(model, st, temp, maxAge, PL, C.P, c, a, f, s);
  }
  return result;
}

function bootstrapVote(model, st, temp, maxAge, PL, P, c, a, f, s) {
  let votes = 0;
  model.boots.forEach((b) => {
    const Tb = lapCostTable(model, st.circuit, temp, maxAge, b);
    const r = solve(Tb, PL, P, st.lap, st.raceLaps);
    if (r.policy[st.lap].action[r.id(c, a, f, s)] >= 0) votes++;
  });
  return votes / model.boots.length;
}

function plan(policy, id, T, PL, n0, N, c, a, f, s, compounds, A) {
  const stops = [], stints = [];
  let total = 0, start = n0, startAge = a;
  for (let n = n0; n <= N; n++) {
    const act = policy[n].action[id(c, a, f, s)];
    total += T[c][Math.min(a + 1, A)];
    if (act >= 0) {
      total += PL[s];
      stints.push({ from: start, to: n, compound: compounds[c], startAge });
      stops.push({ lap: n, fit: compounds[act] });
      f = (f || act !== c) ? 1 : 0; c = act; a = 0; start = n + 1; startAge = 0;
    } else {
      a = Math.min(a + 1, A);
    }
    s = GREEN;
  }
  stints.push({ from: start, to: N, compound: compounds[c], startAge });
  return { stops, stints, tyreCost: total };
}

function windowCurve(policy, id, T, lap, N, c, a, f, s, A, horizon) {
  horizon = horizon || 15;
  const rows = [];
  for (let k = 0; k <= Math.min(horizon, N - lap); k++) {
    const n = lap + k;
    let drive = 0;
    for (let j = 0; j < k; j++) drive += T[c][Math.min(a + j + 1, A)];
    const ss = k === 0 ? s : GREEN;
    rows.push([n, drive + policy[n].pit[id(c, Math.min(a + k, A), f, ss)]]);
  }
  const best = Math.min(...rows.map((r) => r[1]));
  return rows.map(([n, v]) => ({ lap: n, delta: v - best }));
}

function degCurve(model, circ, compound, temp, maxAge) {
  const T = lapCostTable(model, circ, temp, maxAge, null);
  const i = model.compounds.indexOf(compound);
  return Array.from(T[i]).map((v) => v / model.circuits[circ].L);
}

export { initCore, isCoreReady, decide, solve, lapCostTable, pitLosses, degCurve, GREEN, SC, VSC };
