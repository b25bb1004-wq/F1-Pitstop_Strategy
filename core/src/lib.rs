use std::alloc::Layout;
use std::ptr;
use std::slice;

const BIG: f64 = 1e5;

#[no_mangle]
pub extern "C" fn alloc(bytes: usize) -> *mut u8 {
    if bytes == 0 {
        return ptr::null_mut();
    }
    let layout = match Layout::from_size_align(bytes, 8) {
        Ok(l) => l,
        Err(_) => return ptr::null_mut(),
    };
    unsafe { std::alloc::alloc(layout) }
}

#[no_mangle]
pub unsafe extern "C" fn dealloc(ptr: *mut u8, bytes: usize) {
    if ptr.is_null() || bytes == 0 {
        return;
    }
    if let Ok(layout) = Layout::from_size_align(bytes, 8) {
        std::alloc::dealloc(ptr, layout);
    }
}

#[no_mangle]
pub unsafe extern "C" fn solve(
    t_ptr: *const f64,
    pit_loss_ptr: *const f64,
    p_ptr: *const f64,
    nc: usize,
    a1: usize,
    n_laps: usize,
    v_out: *mut f64,
    action_out: *mut i8,
    stay_out: *mut f64,
    pit_out: *mut f64,
) {
    if nc == 0 || a1 == 0 {
        return;
    }
    let size = nc * a1 * 6;
    let v = slice::from_raw_parts_mut(v_out, size);

    for c in 0..nc {
        for a in 0..a1 {
            let base = (c * a1 + a) * 6;
            v[base] = BIG;
            v[base + 1] = BIG;
            v[base + 2] = BIG;
            v[base + 3] = 0.0;
            v[base + 4] = 0.0;
            v[base + 5] = 0.0;
        }
    }

    if n_laps == 0 {
        return;
    }

    let t = slice::from_raw_parts(t_ptr, nc * a1);
    let pl = slice::from_raw_parts(pit_loss_ptr, 3);
    let p = slice::from_raw_parts(p_ptr, 9);
    let total = n_laps * size;
    let actions = slice::from_raw_parts_mut(action_out, total);
    let stays = slice::from_raw_parts_mut(stay_out, total);
    let pits = slice::from_raw_parts_mut(pit_out, total);

    let p_rows = [
        [p[0], p[1], p[2]],
        [p[3], p[4], p[5]],
        [p[6], p[7], p[8]],
    ];
    let pl3 = [pl[0], pl[1], pl[2]];

    let mut ev = vec![0.0_f64; size];
    let mut best_pit = vec![0.0_f64; nc * 6];
    let mut best_c2 = vec![0_i8; nc * 6];
    let a_max = a1 - 1;

    for lap_idx in (0..n_laps).rev() {
        for base in (0..size).step_by(3) {
            let v0 = v[base];
            let v1 = v[base + 1];
            let v2 = v[base + 2];
            for s in 0..3 {
                let pr = p_rows[s];
                ev[base + s] = v2.mul_add(pr[2], v1.mul_add(pr[1], v0 * pr[0]));
            }
        }

        for c in 0..nc {
            for f in 0..2 {
                for s in 0..3 {
                    let mut b_val = f64::INFINITY;
                    let mut b_c2: i8 = 0;
                    for c2 in 0..nc {
                        let f_new = if f == 1 || c2 != c { 1 } else { 0 };
                        let fresh_idx = (c2 * a1 * 2 + f_new) * 3 + s;
                        let val = ev[fresh_idx] + pl3[s];
                        if c2 == 0 || val < b_val {
                            b_val = val;
                            b_c2 = c2 as i8;
                        }
                    }
                    let b_idx = (c * 2 + f) * 3 + s;
                    best_pit[b_idx] = b_val;
                    best_c2[b_idx] = b_c2;
                }
            }
        }

        let lap_off = lap_idx * size;
        let act_slice = &mut actions[lap_off..lap_off + size];
        let stay_slice = &mut stays[lap_off..lap_off + size];
        let pit_slice = &mut pits[lap_off..lap_off + size];

        for c in 0..nc {
            let t_row = &t[c * a1..(c + 1) * a1];
            let c_off = c * a1 * 6;
            let b_c_off = c * 6;
            for a in 0..a1 {
                let an = if a < a_max { a + 1 } else { a_max };
                let lap_cost = t_row[an];
                let k_base = c_off + a * 6;
                let ev_base = c_off + an * 6;
                for fs in 0..6 {
                    let k = k_base + fs;
                    let st = lap_cost + ev[ev_base + fs];
                    let pt = lap_cost + best_pit[b_c_off + fs];
                    stay_slice[k] = st;
                    pit_slice[k] = pt;
                    if pt < st {
                        act_slice[k] = best_c2[b_c_off + fs];
                        v[k] = pt;
                    } else {
                        act_slice[k] = -1;
                        v[k] = if st.is_nan() || pt.is_nan() { f64::NAN } else { st };
                    }
                }
            }
        }
    }
}
