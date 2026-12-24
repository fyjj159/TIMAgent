# -*- coding: utf-8 -*-
"""Tool B —— evaluate_viscosity（Krieger–Dougherty 相对粘度筛查）。

η_rel = (1 - φ/φmax)^(-[η]·φmax)

⚠️ fidelity audit（第 5 条）：本工具只能输出**相对粘度筛查**（screening），
不能输出「看似实验精度的绝对粘度」。原因：

  - φmax 来自 heuristic proxy（见 packing.py，model_fidelity=LOW），非该体系的
    实测/validated 多模态堆积模型；
  - [η] 对颗粒状用 Einstein=2.5（只对理想球严格成立），对高长径比用 handbook
    shape_factor_A（近似，非精确固有粘度）；
  - matrix viscosity 缺省时走 config 量级默认（CONFIG，非该体系实测）。

因此：
  - `relative_viscosity`（无量纲 η_rel）→ 永远是 SCREENING 量；
  - `suspension_viscosity_pa_s`（绝对粘度 = η_rel × η_matrix）→ 只有当
    η_matrix 是 MEASURED/EVIDENCE_DERIVED 时才是有意义的绝对量，否则标
    `suspension_viscosity_fidelity = SCREENING_PROXY`。

K-D 对多模态 / 非球形 / 片状填料的适用域有限：
  - 多模态（bimodal/trimodal）级配会改变有效 φmax，K-D 单 φmax 无法刻画；
  - 非球形 / 片状填料在剪切下取向、增稠行为偏离 K-D（需形状因子修正，仍近似）。

返回：{relative_viscosity, relative_viscosity_level, suspension_viscosity_pa_s,
       suspension_viscosity_fidelity, phi_over_phi_max, processability_risk, status,
       validity_domain, assumptions, missing}
"""
import math

from . import config as C
from . import resolve
from .candidate import _num


def intrinsic_viscosity(morphology):
    """[η]：颗粒状 = 2.5；高长径比用 handbook shape_factor_A。"""
    if morphology in resolve.GRANULAR_MORPH:
        return C.INTRINSIC_VISCOSITY_SPHERE
    pack = resolve.MORPH_DEFAULT_PACK.get(morphology, "random_close")
    cfg = resolve._reuse._morph.get((morphology, pack))
    if cfg and cfg.get("A") is not None:
        return cfg["A"]
    return None


def evaluate_viscosity(candidate, matrix_viscosity_pa_s=None,
                       matrix_viscosity_provenance=None):
    matrix_canon, filler_canons = resolve.match(candidate)
    phi, phi_method, phi_prov, phi_missing = resolve.resolve_phi(candidate, filler_canons)
    phi_max, phi_max_note, phi_max_missing = resolve.resolve_phi_max(candidate, filler_canons)

    morphology = "not_stated"
    for f, canon in zip(candidate.get("fillers", []), filler_canons):
        if f.get("material"):
            morphology = resolve.resolve_morphology(f, canon)
            break

    eta_i = intrinsic_viscosity(morphology)

    # matrix viscosity 是否针对该体系的实测/来源值（非 config 量级默认）
    matrix_is_measured = matrix_viscosity_provenance in (
        C.PROVENANCE_MEASURED, C.PROVENANCE_EVIDENCE_DERIVED)

    assumptions = [
        "Krieger–Dougherty：η_rel = (1 - φ/φmax)^(-[η]·φmax)",
        "颗粒状形貌 [η]=2.5（Einstein 球，仅对理想球严格）",
        "高长径比形貌 [η]≈shape_factor_A（Nielsen 形状因子近似，非精确固有粘度）",
        "假设均匀分散、无团聚、无表面滑移、等温、稳态剪切",
        "多模态级配/非球形/片状填料会改变有效 φmax 与取向，K-D 单 φmax 无法刻画 → 仅筛查",
    ]

    missing = []
    if phi is None:
        missing += phi_missing or ["total_loading"]
    if phi_max is None:
        missing += phi_max_missing or ["phi_max"]
    if eta_i is None:
        missing.append("intrinsic viscosity [η]")

    result = {
        "relative_viscosity": None,
        "relative_viscosity_level": "SCREENING",   # η_rel 永远是筛查量（LOW fidelity φmax/[η]）
        "phi_over_phi_max": (phi / phi_max) if (phi is not None and phi_max) else None,
        "intrinsic_viscosity": eta_i,
        "matrix_viscosity_pa_s": matrix_viscosity_pa_s,
        "matrix_viscosity_provenance": matrix_viscosity_provenance,
        "suspension_viscosity_pa_s": None,
        "suspension_viscosity_fidelity": None,     # 见下：实测→"APPARENT_ABSOLUTE"，否则 SCREENING_PROXY
        "processability_risk": None,
        "status": None,
        "validity_domain": "0 ≤ φ < φmax（K-D 在此域内有效；近 φmax 时发散，不作精确预测）",
        "assumptions": assumptions,
        "missing": missing,
    }

    if missing:
        result["status"] = C.STATUS_INSUFFICIENT
        return result

    r = result["phi_over_phi_max"]
    if phi is None or phi_max is None:
        result["status"] = C.STATUS_INSUFFICIENT
        return result
    if phi >= phi_max:
        result["status"] = C.STATUS_OUTSIDE
        result["processability_risk"] = "diverged"
        result["validity_domain"] = "φ ≥ φmax：K-D 发散，模型域外，不给出相对粘度"
        return result

    eta_rel = math.pow(1.0 - phi / phi_max, -eta_i * phi_max)
    result["relative_viscosity"] = eta_rel
    if matrix_viscosity_pa_s is not None:
        result["suspension_viscosity_pa_s"] = eta_rel * matrix_viscosity_pa_s
        result["suspension_viscosity_fidelity"] = (
            "APPARENT_ABSOLUTE" if matrix_is_measured else "SCREENING_PROXY")

    if r < C.PHI_RATIO_LOW and eta_rel < 10.0:
        result["processability_risk"] = "low"
        result["status"] = C.STATUS_FEASIBLE
    elif r < C.PHI_RATIO_MODERATE and eta_rel < C.ETA_REL_HIGH:
        result["processability_risk"] = "moderate"
        result["status"] = C.STATUS_FEASIBLE
    else:
        result["processability_risk"] = "high"
        result["status"] = C.STATUS_HIGH_RISK
    return result
