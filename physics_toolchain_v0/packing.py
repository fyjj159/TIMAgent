# -*- coding: utf-8 -*-
"""Tool A —— evaluate_packing（填充率 / φmax proxy / 堆积风险）。

⚠️ fidelity audit（第 4 条）：φmax 不是 validated 的多模态堆积模型，而是
handbook_morphology.csv 的「形貌+级配 → 堆积上限」启发式查表。因此它在本工具里
只能作为 **packing_proxy / heuristic_phi_max（model_fidelity = LOW）**，用于筛查
（screening），**不得**当作严格物理约束去判「堆积不可能」。

真正严格的几何下限只有一个：φ > 0.90（R1，体积分数超过 90% 时颗粒间空隙不足以
容纳基体，堆积在几何上不可能）。这个仍是 hard。

两级判据（修正后）：
  φ > 0.90                      → hard，堆积不可能（几何事实，非 proxy）
  φmax < φ ≤ 0.90               → 启发式 proxy：需更高级配（requires_grading），
                                 只作 HIGH_PROCESSABILITY_RISK 筛查信号，非硬违反

返回：{phi, phi_max_estimate(heuristic), phi_max_is_proxy, model_fidelity,
       phi_over_phi_max, packing_risk, status, assumptions, missing}
"""
from . import config as C
from . import resolve
from .candidate import _num


def evaluate_packing(candidate):
    matrix_canon, filler_canons = resolve.match(candidate)
    phi, phi_method, phi_prov, phi_missing = resolve.resolve_phi(candidate, filler_canons)
    phi_max, phi_max_note, phi_max_missing = resolve.resolve_phi_max(candidate, filler_canons)

    missing = []
    if phi is None:
        missing += phi_missing or ["total_loading"]
    if phi_max is None:
        missing += phi_max_missing or ["phi_max"]

    assumptions = [
        "φmax 来自 handbook_morphology.csv（形貌+级配的堆积上限），是启发式查表 proxy，"
        "非 validated 多模态堆积模型 → model_fidelity = LOW",
        "级配（bimodal/trimodal）由填料数量或粒径差异推断",
        "多填料体系用主填料形貌近似整体 φmax（未做混合堆积细分）",
    ]
    if phi_method:
        assumptions.append("φ 解析方式：%s" % phi_method)

    result = {
        "phi": phi,
        "phi_provenance": phi_prov,
        "phi_max_estimate": phi_max,          # 兼容旧字段名；语义为 heuristic_phi_max
        "phi_max_proxy": "heuristic_phi_max",  # audit 第 4 条：proxy 语义重命名
        "phi_max_is_proxy": phi_max is not None,
        "model_fidelity": "LOW" if phi_max is not None else None,
        "phi_max_note": phi_max_note,
        "phi_over_phi_max": (phi / phi_max) if (phi is not None and phi_max) else None,
        "packing_risk": None,
        "status": None,
        "assumptions": assumptions,
        "missing": missing,
    }

    if missing:
        result["status"] = C.STATUS_INSUFFICIENT
        return result

    r = result["phi_over_phi_max"]
    if phi > 0.90:
        # 唯一严格几何下限（非 proxy）
        result["packing_risk"] = "packing_impossible"
        result["status"] = C.STATUS_OUTSIDE
    elif phi_max is not None and phi > phi_max:
        # heuristic φmax 仅作筛查信号：需更高级配，不判「超出堆积上限」的硬违反。
        result["packing_risk"] = "requires_grading"
        result["status"] = C.STATUS_HIGH_RISK
    else:
        if r is not None:
            if r < C.PHI_RATIO_LOW:
                result["packing_risk"] = "low"
                result["status"] = C.STATUS_FEASIBLE
            elif r < C.PHI_RATIO_MODERATE:
                result["packing_risk"] = "moderate"
                result["status"] = C.STATUS_FEASIBLE
            else:
                result["packing_risk"] = "high"
                result["status"] = C.STATUS_HIGH_RISK
        else:
            result["packing_risk"] = "moderate"
            result["status"] = C.STATUS_FEASIBLE
    return result
