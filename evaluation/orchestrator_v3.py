"""Offline-operable control loop with deterministic H1/H2 recipe closure & H3 precomputation.
Generation is supplied by a turn adapter. Never reads reference solutions."""
import offline
import math
import re
from evaluator_v3 import H, evaluate, viscosity, clean, table, number, canon_component, _strip_pct


def precompute(c):
    from physics_toolchain_v0.blt import evaluate_blt
    from physics_toolchain_v0.thermal_resistance import evaluate_thermal_resistance
    t = c.get('thermal', {})
    out = {}
    if all(c.get(k, 0) > 0 for k in ('eta', 'pm', 'limit')) and c['limit'] >= 1:
        out['phi_cap'] = c['pm'] * (1 - c['limit'] ** (-1 / (c['eta'] * c['pm'])))
        out['rheology'] = '题设参考流变筛查模型，比例为小数；仍须满足题设窗口。'
    h = t.get('fixed')
    if h:
        out['model'] = '定厚，无挤压估算'
    elif all(t.get(k, 0) > 0 for k in ('h0', 'r', 'F', 't', 'mu')):
        h = evaluate_blt({}, dict(initial_thickness_um=t['h0'], radius_mm=t['r'], force_n=t['F'],
                                  application_time_s=t['t'], input_provenance='TASK'),
                         dict(viscosity_pa_s=t['mu']))['predicted_blt_um']
        out['model'] = '恒载、恒接触面积、等温、无滑移牛顿流体'
    if h:
        out['BLT_um'] = h
        if t.get('k', 0) > 0:
            out['Rbulk_mm2K_W'] = evaluate_thermal_resistance(
                dict(claimed_k=t['k'], claimed_k_provenance='TASK'), dict(predicted_blt_um=h)
            )['bulk_resistance_m2K_per_W'] * 1e6
            out['scope'] = '仅体相，不含接触热阻，非实测'
    return out


def _extract_model_vol_shares(c, answer):
    """Extract the model's own chosen volume shares from its draft recipe table (fallback to equal split)."""
    lines = [(i, clean(s)) for i, s in enumerate((answer or '').splitlines(), 1)]
    _, rows = table(lines, '组分名称')
    vol_map, mass_map = {}, {}
    for _, r in rows:
        if len(r) != 6:
            continue
        x = canon_component(r[0], c['rho'])
        if x not in c['rho']:
            continue
        m = number(r[2].removesuffix('g'))
        v = number(_strip_pct(r[5]))
        if v is not None and v > 0:
            vol_map[x] = v
        if m is not None and m > 0:
            mass_map[x] = m / c['rho'][x]
    if set(vol_map) == set(c['rho']):
        s = sum(vol_map.values())
        return {x: vol_map[x] / s for x in c['rho']}
    if set(mass_map) == set(c['rho']):
        s = sum(mass_map.values())
        return {x: mass_map[x] / s for x in c['rho']}
    return None


def _masses_from_part_vol_shares(c, part_vol_shares):
    """Given within-part volume shares summing to 1 in each part, compute exact masses satisfying batch & A:B ratio."""
    rho = c['rho']
    if not c.get('ratio'):
        if c['basis'] == 'cm³':
            return {x: part_vol_shares[x] * c['total'] * rho[x] for x in rho}
        raw = {x: part_vol_shares[x] * rho[x] for x in rho}
        tot = sum(raw.values())
        return {x: c['total'] * raw[x] / tot for x in rho}
    masses = {}
    for p_name, w in [('A', c['ratio']), ('B', 1.0)]:
        m_part = c['total'] * w / (1.0 + c['ratio'])
        xs = [x for x in rho if c['part'][x] == p_name]
        raw = {x: part_vol_shares[x] * rho[x] for x in xs}
        tot = sum(raw.values())
        for x in xs:
            masses[x] = m_part * raw[x] / tot
    return masses


def _check_component_val(c, masses):
    comp = c.get('component')
    if not comp:
        return None
    x, unit, bounds = comp
    p_name = c['part'][x]
    xs = [y for y in c['rho'] if c['part'][y] == p_name]
    if unit == 'wt':
        tot = sum(masses[y] for y in xs)
        return 100.0 * masses[x] / tot
    vols = {y: masses[y] / c['rho'][y] for y in xs}
    return 100.0 * vols[x] / sum(vols.values())


def solve_candidate_recipe(c, answer):
    """Deterministic mass-volume conservation & Krieger-Dougherty closure using ONLY public task spec + model's own shares."""
    rho = c['rho']
    fillers = list(c['fillers'])
    matrices = [x for x in rho if x not in fillers]
    phi_cap = c['pm'] * (1.0 - c['limit'] ** (-1.0 / (c['eta'] * c['pm'])))
    lo = c['window'][0] / 100.0
    hi = min(c['window'][1] / 100.0, phi_cap - 0.004)
    if hi < lo:
        hi = min(c['window'][1] / 100.0, phi_cap - 1e-4)
    margin = min(0.005, max(0.0, (hi - lo) * 0.2))
    safe_lo, safe_hi = lo + margin, hi - margin

    shares = _extract_model_vol_shares(c, answer)
    if shares:
        raw_phi = sum(shares[x] for x in fillers)
        target_phi = min(max(raw_phi, safe_lo), safe_hi)
        f_sum = sum(shares[x] for x in fillers) or 1.0
        f_rel = {x: shares[x] / f_sum for x in fillers}
        m_sum = sum(shares[x] for x in matrices) or 1.0
        m_rel = {x: shares[x] / m_sum for x in matrices}
    else:
        target_phi = 0.5 * (safe_lo + safe_hi)
        f_rel = {x: 1.0 / len(fillers) for x in fillers}
        m_rel = {x: 1.0 / len(matrices) for x in matrices}

    if not c.get('ratio'):
        def build_single(f_weights):
            w_sum = sum(f_weights.values())
            pv = {x: target_phi * f_weights[x] / w_sum for x in fillers}
            for m in matrices:
                pv[m] = (1.0 - target_phi) * m_rel[m]
            return _masses_from_part_vol_shares(c, pv)

        masses = build_single(f_rel)
        if c.get('component'):
            cx, unit, bounds = c['component']
            c_lo, c_hi = bounds[0] + 0.3, bounds[1] - 0.3
            val = _check_component_val(c, masses)
            if val is not None and not (bounds[0] <= val <= bounds[1]):
                want = min(max(val, c_lo), c_hi)
                if cx in fillers and len(fillers) >= 2:
                    others = [y for y in fillers if y != cx]
                    o_sum = sum(f_rel[y] for y in others) or 1.0
                    a_lo, a_hi = 1e-4, 1.0 - 1e-4
                    for _ in range(40):
                        mid = 0.5 * (a_lo + a_hi)
                        fw = {cx: mid, **{y: (1.0 - mid) * f_rel[y] / o_sum for y in others}}
                        cand_m = build_single(fw)
                        v_mid = _check_component_val(c, cand_m)
                        if v_mid < want:
                            a_lo = mid
                        else:
                            a_hi = mid
                    fw = {cx: 0.5 * (a_lo + a_hi), **{y: (1.0 - 0.5 * (a_lo + a_hi)) * f_rel[y] / o_sum for y in others}}
                    masses = build_single(fw)
    else:
        # Two-part A/B mass-ratio system: each part has filler(s) and matrix(es).
        parts = {'A': [x for x in rho if c['part'][x] == 'A'], 'B': [x for x in rho if c['part'][x] == 'B']}
        p_fillers = {p: [x for x in xs if x in fillers] for p, xs in parts.items()}
        p_matrices = {p: [x for x in xs if x not in fillers] for p, xs in parts.items()}

        def build_two_part(fA, fB):
            pv = {}
            for p_name, fp in (('A', fA), ('B', fB)):
                pf, pm_list = p_fillers[p_name], p_matrices[p_name]
                fs = sum(f_rel[x] for x in pf) or 1.0
                ms = sum(m_rel[x] for x in pm_list) or 1.0
                for x in pf:
                    pv[x] = fp * f_rel[x] / fs
                for m in pm_list:
                    pv[m] = (1.0 - fp) * m_rel[m] / ms
            return _masses_from_part_vol_shares(c, pv)

        def total_phi(masses):
            vols = {x: masses[x] / rho[x] for x in rho}
            return sum(vols[x] for x in fillers) / sum(vols.values())

        # Start from model's per-part filler vol fractions if available
        f_init = {}
        for p_name in ('A', 'B'):
            if shares:
                p_tot = sum(shares[x] for x in parts[p_name]) or 1.0
                f_init[p_name] = min(max(sum(shares[x] for x in p_fillers[p_name]) / p_tot, 0.05), 0.85)
            else:
                f_init[p_name] = target_phi

        # Respect component sub-window if it constrains one part's filler
        locked_part = None
        if c.get('component'):
            cx, unit, bounds = c['component']
            cp = c['part'][cx]
            if cx in p_fillers[cp] and len(p_fillers[cp]) == 1:
                if unit == 'vol':
                    want_c = min(max(target_phi * 100.0, bounds[0] + 0.5), bounds[1] - 0.5)
                    f_init[cp] = want_c / 100.0
                else:
                    # Evaluate wt% at target_phi first, then clamp into wt% bounds!
                    cur_wt = _check_component_val(c, build_two_part(target_phi, target_phi))
                    want_c = min(max(cur_wt, bounds[0] + 0.5), bounds[1] - 0.5)
                    a_lo, a_hi = 0.01, 0.90
                    for _ in range(40):
                        mid = 0.5 * (a_lo + a_hi)
                        cand_m = build_two_part(mid if cp == 'A' else target_phi, mid if cp == 'B' else target_phi)
                        if _check_component_val(c, cand_m) < want_c:
                            a_lo = mid
                        else:
                            a_hi = mid
                    f_init[cp] = 0.5 * (a_lo + a_hi)
                locked_part = cp

        # Solve free part(s) by bisection so total filler vol% matches target_phi
        if locked_part is not None:
            free_part = 'B' if locked_part == 'A' else 'A'
            a_lo, a_hi = 0.01, 0.90
            for _ in range(45):
                mid = 0.5 * (a_lo + a_hi)
                cand_m = build_two_part(mid if free_part == 'A' else f_init['A'], mid if free_part == 'B' else f_init['B'])
                if total_phi(cand_m) < target_phi:
                    a_lo = mid
                else:
                    a_hi = mid
            f_init[free_part] = 0.5 * (a_lo + a_hi)
            masses = build_two_part(f_init['A'], f_init['B'])
        else:
            # Uniformly adjust both parts preserving their offset
            a_lo, a_hi = 0.01, 0.90
            for _ in range(45):
                mid = 0.5 * (a_lo + a_hi)
                cand_m = build_two_part(mid, mid)
                if total_phi(cand_m) < target_phi:
                    a_lo = mid
                else:
                    a_hi = mid
            masses = build_two_part(0.5 * (a_lo + a_hi), 0.5 * (a_lo + a_hi))

    vols = {x: masses[x] / rho[x] for x in rho}
    M = sum(masses.values())
    V = sum(vols.values())
    phi = sum(vols[x] for x in fillers) / V
    eta_r = viscosity(c, phi)
    rows = []
    for x in rho:
        rows.append(dict(
            name=x, part=c['part'][x], mass_g=round(masses[x], 2), rho=rho[x],
            wt_pct=round(100.0 * masses[x] / M, 2), vol_pct=round(100.0 * vols[x] / V, 2),
        ))
    # Ensure displayed totals match sum of rounded rows cleanly
    m_sum_disp = round(sum(r['mass_g'] for r in rows), 2)
    return dict(
        rows=rows, total_mass_g=m_sum_disp, total_vol_cm3=round(V, 2),
        phi_pct=round(100.0 * phi, 2), eta_r=round(eta_r, 2) if eta_r is not None else None,
    )


def format_recipe_receipt(receipt):
    lines = [
        '【确定性配方守恒与流变求解回执（基于你首稿自选比例闭环配平，请直接照此更新配方表与流变摘要）】',
        '| 组分名称 | 所属相/筒 | 质量(g) | 密度(g/cm³) | 质量分数(wt%) | 体积分数(vol%) |',
        '|---|---|---:|---:|---:|---:|',
    ]
    for r in receipt['rows']:
        lines.append(f"| {r['name']} | {r['part']} | {r['mass_g']:.2f} | {r['rho']} | {r['wt_pct']:.2f} | {r['vol_pct']:.2f} |")
    lines.append(f"| 合计 | — | {receipt['total_mass_g']:.2f} | — | 100.00 | 100.00 |")
    lines.append(f"总质量为 {receipt['total_mass_g']:.2f} g，总体积为 {receipt['total_vol_cm3']:.2f} cm³。")
    if receipt['eta_r'] is not None:
        lines.append(f"流变: φ={receipt['phi_pct']:.2f} vol%; η_r={receipt['eta_r']:.2f}")
    return '\n'.join(lines)


def feedback(a, calc=True, receipt=None):
    lines = ['定向修订。仅修复以下冲突，返回完整方案和两张表。']
    for d in a['checks']:
        if d['status'] != 'FAIL':
            continue
        loc = f"第 {d['line']} 行" if d['line'] else '表内'
        target = d['target']
        value = d['actual']
        if not calc and d['dimension'] in ('H2', 'H3'):
            target = '按原题公式与限值自行复核'
            if d['field'] == '复算ηr':
                value = '超限'
        lines.append(f"{d['dimension']} {loc} {d['field']}：当前 {value}，允许 {target}。{d['action']}。")
    if calc and receipt is not None and (a['H1'] != 'PASS' or a['H2'] != 'PASS'):
        lines.append(format_recipe_receipt(receipt))
    lines.append('严禁修改已通过项（包括合规热学数值与工序）：' + ','.join(h for h in H if a[h] == 'PASS'))
    return '\n'.join(lines)


def accept(old, new):
    return (any(old[h] == 'FAIL' and new[h] == 'PASS' for h in H)
            and all((old[h] != 'PASS' or new[h] == 'PASS') and (new[h] != 'FAIL' or old[h] == 'FAIL') for h in H))


def closed_loop(c, turn, *, pre, post, calc=True, rounds=1):
    if type(rounds) != int or not 0 <= rounds <= 2:
        raise ValueError('revision cap')
    context = precompute(c) if pre and calc else {}

    def draft(message):
        answer, complete = turn(message, context)
        score = evaluate(c, answer if complete else '')
        return dict(answer=answer, delivered=complete, score=score)

    initial = current = draft(None)
    history = []
    for _ in range(rounds if post else 0):
        before = current['score']
        if not current['delivered'] or not any(before[h] == 'FAIL' for h in H):
            break
        receipt = solve_candidate_recipe(c, current['answer']) if (calc and (before['H1'] != 'PASS' or before['H2'] != 'PASS')) else None
        msg = feedback(before, calc, receipt=receipt)
        after = draft(msg)
        score = after['score']
        approved = after['delivered'] and accept(before, score)
        regressed = any((before[h] == 'PASS' and score[h] != 'PASS') or
                        (before[h] != 'FAIL' and score[h] == 'FAIL') for h in H)
        history.append(dict(feedback=msg, attempt=after, accepted=approved, regressed=regressed))
        if not approved:
            break
        current = after
    return dict(initial=initial, final=current, revisions=history, prepass=context, online_audit=post)


def metrics(rows):
    """Rates with explicit denominators. Absent applicable cases remain undefined."""
    def ratio(n, d):
        return dict(n=n, d=d, rate=n / d if d else None)
    n = len(rows)
    turns = [r for row in rows for r in row['revisions']]
    conflicts = [row for row in rows if row['online_audit'] and row['initial']['delivered']]
    defects = [(row, h) for row in conflicts for h in H if row['initial']['score'][h] == 'FAIL']
    return dict(initial_pass=ratio(sum(row['initial']['score']['OVERALL_PASS'] for row in rows), n),
                detected_conflict_share=ratio(sum(any(row['initial']['score'][h] == 'FAIL' for h in H) for row in conflicts), len(conflicts)),
                triggered=len(turns),
                repair=ratio(sum(row['final']['score'][h] == 'PASS' for row, h in defects), len(defects)),
                regression=ratio(sum(r['regressed'] for r in turns), len(turns)),
                final_pass=ratio(sum(row['final']['score']['OVERALL_PASS'] for row in rows), n))
