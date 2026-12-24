# -*- coding: utf-8 -*-
"""candidate.py —— 面向 TIM 材料—工艺协同设计的结构化 Candidate。

Schema（字段见下）。每个数值/材料字段都显式携带 provenance ∈
{MEASURED, EVIDENCE_DERIVED, GENERATED, UNKNOWN, CONFIG}，用于区分
「有证据支撑」与「生成/未知」，绝不把 generated 值标成 measured。

Candidate = {
  "candidate_id": str,
  "matrix": {
      "material": str | None,           # 基体材料名（原始）
      "viscosity_if_known": float | None,  # 基体粘度 Pa·s（若已知）
      "viscosity_provenance": PROV | None,
      "provenance": PROV,               # 基体身份 provenance
  },
  "fillers": [ {                        # 至少 1 个
      "material": str | None,
      "morphology": str | None,         # spherical/platelet/fiber/irregular/...
      "particle_size_um": float | None,
      "loading_value": float | None,    # 该填料用量（若单列）
      "loading_unit": str | None,       # "wt%" / "vol%"
      "intrinsic_k": float | None,      # 该填料导热（candidate 携带，非权威）
      "provenance": PROV,               # 该填料身份+用量 provenance
  } ],
  "total_loading": {"value": float | None, "unit": str | None, "provenance": PROV},
  "surface_treatment": str | None,      # 表面处理描述
  "process": {
      "mixing": str | None, "degassing": str | None,
      "pressing": str | None, "curing": str | None,
      "cure_temp_c": float | None,
  },
  "claimed_k": float | None,            # 声称导热 W/(m·K)
  "claimed_k_provenance": PROV,
}
"""
from . import config as C


def matrix(material=None, viscosity_if_known=None, viscosity_provenance=None,
           provenance=C.PROVENANCE_UNKNOWN):
    """构造 matrix 字段。viscosity_if_known 若给出，必须带 provenance。"""
    return {
        "material": material,
        "viscosity_if_known": viscosity_if_known,
        "viscosity_provenance": viscosity_provenance,
        "provenance": provenance,
    }


def filler(material=None, morphology=None, particle_size_um=None,
           loading_value=None, loading_unit=None, intrinsic_k=None,
           provenance=C.PROVENANCE_UNKNOWN):
    """构造单个 filler 字段。"""
    return {
        "material": material,
        "morphology": morphology,
        "particle_size_um": particle_size_um,
        "loading_value": loading_value,
        "loading_unit": loading_unit,
        "intrinsic_k": intrinsic_k,
        "provenance": provenance,
    }


def new_candidate(candidate_id, matrix=None, fillers=None, total_loading=None,
                  surface_treatment=None, process=None, claimed_k=None,
                  claimed_k_provenance=C.PROVENANCE_UNKNOWN):
    """构造完整 Candidate。所有 dict 字段拷贝后返回，避免共享引用。"""
    return {
        "candidate_id": candidate_id,
        "matrix": dict(matrix) if matrix else {
            "material": None, "viscosity_if_known": None,
            "viscosity_provenance": None, "provenance": C.PROVENANCE_UNKNOWN,
        },
        "fillers": [dict(f) for f in (fillers or [])],
        "total_loading": dict(total_loading) if total_loading else {
            "value": None, "unit": None, "provenance": C.PROVENANCE_UNKNOWN,
        },
        "surface_treatment": surface_treatment,
        "process": dict(process) if process else {
            "mixing": None, "degassing": None, "pressing": None,
            "curing": None, "cure_temp_c": None,
        },
        "claimed_k": claimed_k,
        "claimed_k_provenance": claimed_k_provenance,
    }


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def primary_filler(candidate):
    """返回主填料（第一个有 material 的 filler），无则 None。"""
    for f in candidate.get("fillers", []):
        if f.get("material"):
            return f
    return None


def max_particle_size_um(candidate):
    """所有 filler 里的最大粒径；无则 None。"""
    sizes = [_num(f.get("particle_size_um"))
             for f in candidate.get("fillers", [])
             if _num(f.get("particle_size_um")) is not None]
    return max(sizes) if sizes else None
