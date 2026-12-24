# -*- coding: utf-8 -*-
"""resolve.py —— 依赖 handbook 的解析层（不填造数值，解析不到返回 None + missing）。

把 Candidate 里的「材料名 / 形貌 / loading」解析为物理工具需要的：
  - canon 名（材料匹配）
  - φ（填料体积分数）
  - φmax（形貌 + 级配 → 堆积上限）
  - k_eff / density（handbook 查表）
  - to_physics_candidate：映射到 physics_verifier 的 candidate schema

所有解析显式返回 provenance 与 missing，缺失即 None，绝不补造。
"""
from . import _reuse, config as C
from .candidate import _num

# 形貌 → 默认堆积态（无级配时）
MORPH_DEFAULT_PACK = {
    "spherical": "random_close",
    "angular": "random_close",
    "irregular": "random_close",
    "dendritic": "random_close",
    "platelet": "random_3d",
    "flake": "random_3d",
    "fiber": "random_3d",
    "whisker": "random_3d",
    "liquid": "continuous",
    "matrix": "continuous",
    "not_stated": "random_close",
}

# 颗粒状（近球形/块状）形貌 —— 用 Einstein [η]=2.5；其余高长径比用 shape_factor_A
GRANULAR_MORPH = {"spherical", "angular", "irregular", "dendritic"}


def match(candidate):
    """解析 matrix canon 与每个 filler canon。返回 (matrix_canon, [filler_canon...])。"""
    mat_material = candidate.get("matrix", {}).get("material")
    matrix_canon = _reuse.match_material(mat_material, _reuse._canon_info, _reuse._candidates) \
        if mat_material else None
    filler_canons = []
    for f in candidate.get("fillers", []):
        m = f.get("material")
        filler_canons.append(_reuse.match_material(m, _reuse._canon_info, _reuse._candidates)
                             if m else None)
    return matrix_canon, filler_canons


def material_info(canon):
    return _reuse._canon_info.get(canon) if canon else None


def material_density(canon):
    info = material_info(canon)
    return info.get("density") if info else None


def filler_k_eff(canon, f=None):
    """填料等效导热（权威值）：handbook k_effective（各向异性取 through-plane）。"""
    info = material_info(canon)
    return _reuse.k_effective(info) if info else None


def filler_k_referenced(canon, f):
    """候选「引用」的填料导热：优先 candidate 给的 intrinsic_k，否则 handbook k_eff。

    用于 R5 各向异性误用检查——若 candidate 把 BN 的面内值 300 当成引用值，
    R5 会据此报 hard。权威上界（R2/R2b）仍用 filler_k_eff 的 through-plane。
    """
    ik = _num(f.get("intrinsic_k"))
    if ik is not None:
        return ik
    return filler_k_eff(canon, f)


def matrix_k(canon):
    info = material_info(canon)
    return _reuse.k_effective(info) if info else None


def resolve_morphology(f, canon):
    """解析单个填料形貌：优先 candidate 显式 morphology，否则 handbook 默认，否则 not_stated。"""
    m = (str(f.get("morphology", "")).strip() or None)
    if m:
        return m
    info = material_info(canon)
    if info and info.get("morphology_default"):
        return info["morphology_default"]
    return "not_stated"


def resolve_size_distribution(candidate, filler_canons):
    """由填料数量/粒径差异推断级配：bimodal / trimodal / not_stated。"""
    distinct_sizes = set()
    for f in candidate.get("fillers", []):
        ps = _num(f.get("particle_size_um"))
        if ps is not None:
            distinct_sizes.add(round(ps, 2))
    if len(distinct_sizes) >= 3:
        return "trimodal"
    if len(distinct_sizes) == 2 or len(candidate.get("fillers", [])) >= 2:
        return "bimodal"
    return "not_stated"


def resolve_phi_max(candidate, filler_canons):
    """解析 φmax：形貌 + 级配 → handbook 堆积上限。

    返回 (phi_max, note, missing)。bimodal/trimodal 只在 handbook 有对应
    (morphology, packing_state) 配置时才提升 φmax；否则退回单峰堆积态。
    """
    pf = None
    for f, canon in zip(candidate.get("fillers", []), filler_canons):
        if f.get("material"):
            pf = f
            break
    if pf is None:
        return None, "无主填料，无法确定堆积形貌", ["filler morphology"]

    morphology = resolve_morphology(pf, filler_canons[0] if filler_canons else None)
    sd = resolve_size_distribution(candidate, filler_canons)

    if sd in ("bimodal", "trimodal"):
        cfg = _reuse._morph.get((morphology, sd))
        if cfg and cfg.get("phi_max") is not None:
            return cfg["phi_max"], "形貌 %s + %s 级配" % (morphology, sd), []
        # handbook 无该形貌的级配 φmax → 退回单峰
        note = "形貌 %s 无 %s 级配 φmax，退回单峰堆积" % (morphology, sd)

    pack = MORPH_DEFAULT_PACK.get(morphology, "random_close")
    cfg = _reuse._morph.get((morphology, pack))
    if cfg and cfg.get("phi_max") is not None:
        return cfg["phi_max"], ("形貌 %s 单峰(%s)" % (morphology, pack)), []

    return None, "handbook 缺形貌 %s 的 φmax" % morphology, ["phi_max"]


def resolve_phi(candidate, filler_canons):
    """解析填料总体积分数 φ。

    优先 per-filler loading（多填料精确）：所有 filler 都有 loading 时，
    用 resolve_filler_vol_fractions 求 φ = Σ φ_i（wt% 走密度混合换算）。
    否则 candidate.total_loading：
      - unit == "vol%" → φ = value/100
      - unit == "wt%"  → 用密度换算 φ = (w/ρf)/(w/ρf + (1-w)/ρm)，单主填料 + 基体密度齐
    否则用 fillers 的 vol% 求和。
    返回 (phi, method, provenance, missing)。
    """
    fillers = candidate.get("fillers", [])
    if fillers and all(_num(f.get("loading_value")) is not None for f in fillers):
        vols = resolve_filler_vol_fractions(candidate)
        if not vols["missing"]:
            phi = sum(vols["fillers"])
            return phi, "per-filler loading 多填料", \
                fillers[0].get("provenance", C.PROVENANCE_UNKNOWN), []

    tl = candidate.get("total_loading", {})
    tv = _num(tl.get("value"))
    tu = (tl.get("unit") or "").strip().lower()
    if tv is not None and tu:
        if tu in ("vol%", "vol", "v%", "%vol"):
            return tv / 100.0, "total_loading vol%", tl.get("provenance", C.PROVENANCE_UNKNOWN), []
        if tu in ("wt%", "wt", "w%", "%wt", "mass%"):
            pf = None
            pcanon = None
            for f, canon in zip(candidate.get("fillers", []), filler_canons):
                if f.get("material"):
                    pf, pcanon = f, canon
                    break
            mcanon = match(candidate)[0]
            rho_f = material_density(pcanon)
            rho_m = material_density(mcanon)
            if rho_f is None or rho_m is None:
                missing = []
                if rho_f is None:
                    missing.append("filler density")
                if rho_m is None:
                    missing.append("matrix density")
                return None, "wt% 需密度换算", tl.get("provenance", C.PROVENANCE_UNKNOWN), missing
            w = tv / 100.0
            phi = (w / rho_f) / (w / rho_f + (1.0 - w) / rho_m)
            return phi, "wt%→vol% 密度换算", tl.get("provenance", C.PROVENANCE_UNKNOWN), []

    # 否则用 fillers vol% 求和
    vol_fracs = []
    missing = []
    for f in candidate.get("fillers", []):
        lv = _num(f.get("loading_value"))
        lu = (f.get("loading_unit") or "").strip().lower()
        if lv is None:
            continue
        if lu in ("vol%", "vol", "v%", "%vol"):
            vol_fracs.append(lv / 100.0)
        elif lu in ("wt%", "wt", "w%", "%wt", "mass%"):
            return None, "wt% 需密度换算（按 filler 未实现多填料密度换算）", \
                f.get("provenance", C.PROVENANCE_UNKNOWN), ["per-filler density"]
    if vol_fracs:
        return sum(vol_fracs), "fillers vol% 求和", \
            candidate["fillers"][0].get("provenance", C.PROVENANCE_UNKNOWN), []
    return None, None, C.PROVENANCE_UNKNOWN, ["total_loading"]


def resolve_filler_vol_fractions(candidate):
    """每个填料体积分数 φ_i 与基体 φ_m（用于多填料精确并联上界 R2b_exact）。

    支持 per-filler loading_value + loading_unit：
      vol% 直接；wt% 需各填料密度 + 基体密度（混合换算）。
    缺任一密度 / 用量 / 单位 → missing，不填造。
    返回 {"matrix": φ_m|None, "fillers": [φ_i|None...], "missing": [str]}。
    """
    matrix_canon, filler_canons = match(candidate)
    rho_m = material_density(matrix_canon)
    fillers = candidate.get("fillers", [])

    wt_pairs = []      # (w_i, rho_i)
    vol_fracs = []
    all_vol = True
    for f, canon in zip(fillers, filler_canons):
        lv = _num(f.get("loading_value"))
        lu = (f.get("loading_unit") or "").strip().lower()
        if lv is None:
            return {"matrix": None, "fillers": [None] * len(fillers),
                    "missing": ["per-filler loading"]}
        if lu in ("wt%", "wt", "w%", "%wt", "mass%"):
            rho_i = material_density(canon)
            if rho_i is None:
                return {"matrix": None, "fillers": [None] * len(fillers),
                        "missing": ["filler density"]}
            wt_pairs.append((lv / 100.0, rho_i))
            all_vol = False
        elif lu in ("vol%", "vol", "v%", "%vol"):
            vol_fracs.append(lv / 100.0)
        else:
            return {"matrix": None, "fillers": [None] * len(fillers),
                    "missing": ["filler loading unit"]}

    if all_vol:
        phi_m = 1.0 - sum(vol_fracs)
        if phi_m < 0:
            return {"matrix": None, "fillers": vol_fracs,
                    "missing": ["loading sums > 100%"]}
        return {"matrix": phi_m, "fillers": vol_fracs, "missing": []}

    if rho_m is None:
        return {"matrix": None, "fillers": [None] * len(fillers),
                "missing": ["matrix density"]}
    total_w = sum(w for w, _ in wt_pairs)
    w_m = 1.0 - total_w
    if w_m < 0:
        return {"matrix": None, "fillers": [None] * len(fillers),
                "missing": ["loading sums > 100%"]}
    denom = sum(w / r for w, r in wt_pairs) + w_m / rho_m
    phi_fillers = [(w / r) / denom for w, r in wt_pairs]
    phi_m = (w_m / rho_m) / denom
    return {"matrix": phi_m, "fillers": phi_fillers, "missing": []}


def to_physics_candidate(candidate, phi, phi_max, filler_canons):
    """把本工具链 Candidate 映射到 physics_verifier.candidate 的字段（供 R1–R6 复用）。"""
    matrix_canon, _ = match(candidate)
    k_vals = []
    for f, canon in zip(candidate.get("fillers", []), filler_canons):
        if f.get("material"):
            ke = filler_k_eff(canon, f)
            if ke is not None:
                k_vals.append(ke)
    k_filler_eff = max(k_vals) if k_vals else None
    k_matrix = matrix_k(matrix_canon)

    morphology = "not_stated"
    for f, canon in zip(candidate.get("fillers", []), filler_canons):
        if f.get("material"):
            morphology = resolve_morphology(f, canon)
            break
    sd = resolve_size_distribution(candidate, filler_canons)

    components = []
    if matrix_canon:
        components.append({"material_canon": matrix_canon, "role": "matrix",
                           "k_referenced": k_matrix})
    for i, (f, canon) in enumerate(zip(candidate.get("fillers", []), filler_canons)):
        if canon:
            role = "filler_primary" if i == 0 else "filler"
            components.append({"material_canon": canon, "role": role,
                               "k_referenced": filler_k_referenced(canon, f)})

    from .candidate import max_particle_size_um
    return {
        "filler_vol_pct": (phi * 100.0) if phi is not None else None,
        "phi_max": phi_max,
        "packing_ratio": (phi / phi_max) if (phi is not None and phi_max) else None,
        "k_filler_eff": k_filler_eff,
        "k_matrix": k_matrix,
        "morphology_used": morphology,
        "size_distribution": sd,
        "matrix_canon": matrix_canon,
        "filler_primary_canon": next((c for c in filler_canons if c), None),
        "components": components,
        "process": {
            "cure_temp_c": candidate.get("process", {}).get("cure_temp_c"),
            "sinter_temp_c": None,
        },
        "max_particle_size_um": max_particle_size_um(candidate),
        "k_claimed": candidate.get("claimed_k"),
        "k_claimed_unit": "W/mK",
    }
