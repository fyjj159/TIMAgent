# -*- coding: utf-8 -*-
"""Tool D —— evaluate_thermal_resistance（R_bulk = BLT / k）。

只给 bulk 热阻。接触热阻（Rc1/Rc2）未知时绝不假设为 0 并叫 total resistance：

    R_total = Rc1 + BLT/k + Rc2

返回：{bulk_resistance, contact_resistance_status, total_resistance_if_available,
       thermal_conductivity, thermal_conductivity_source, status}
"""
from . import config as C


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def evaluate_thermal_resistance(candidate, blt_result):
    k = _num(candidate.get("claimed_k"))
    blt_um = _num(blt_result.get("predicted_blt_um")) if blt_result else None
    k_prov = candidate.get("claimed_k_provenance", C.PROVENANCE_UNKNOWN)

    missing = []
    if k is None:
        missing.append("claimed_k (导热率)")
    if blt_um is None:
        missing.append("predicted_blt")

    result = {
        "bulk_resistance_m2K_per_W": None,
        "thermal_conductivity": k,
        "thermal_conductivity_source": k_prov,
        "contact_resistance_status": "UNKNOWN",
        "total_resistance_if_available": None,
        "assumptions": [
            "R_bulk = BLT / k（仅体相热阻，不含界面）",
            "接触热阻 Rc1/Rc2 未知 → 不给 total resistance（不假设为 0）",
            "若 Rc1/Rc2 由用户提供，则 R_total = Rc1 + BLT/k + Rc2",
        ],
        "missing": missing,
        "status": None,
    }

    if missing:
        result["status"] = C.STATUS_INSUFFICIENT
        return result

    if k <= 0:
        result["status"] = C.STATUS_OUTSIDE
        result["missing"] = ["claimed_k <= 0"]
        return result
    if blt_um <= 0:
        result["status"] = C.STATUS_OUTSIDE
        result["missing"] = ["predicted_blt <= 0"]
        return result

    # R_bulk = BLT(m) / k(W/m·K) = m²·K/W
    r_bulk = (blt_um * 1e-6) / k
    result["bulk_resistance_m2K_per_W"] = r_bulk
    # 也可读作 K·mm²/W 的等价量（×1e6 得 mm²·K/W），在报告里换算即可
    result["status"] = C.STATUS_FEASIBLE
    return result
