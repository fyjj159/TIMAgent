# -*- coding: utf-8 -*-
"""Physics Toolchain v0 —— 面向「高导热—可加工性矛盾」的确定性物理评估层。

本工具链是纯确定性 / physics-based（零 LLM、零网络、零图数据库）：
  Tool A  evaluate_packing            —— 填充率 / φmax / 堆积风险
  Tool B  evaluate_viscosity          —— Krieger–Dougherty 相对粘度 / 工艺性风险
  Tool C  evaluate_blt                —— 幂律挤压流动 BLT（退化到 Stefan）
  Tool D  evaluate_thermal_resistance —— R_bulk = BLT / k；接触热阻未知不假设为 0
  evaluate_candidate                  —— 统一编排 A/B/C/D + 硬约束 R1–R6 → PhysicsEvaluation
  parse_candidate                     —— Round-0 文本答案 → 结构化 Candidate

设计约束（详见 design_review.md）：
  - 每个数值字段显式携带 provenance（MEASURED/EVIDENCE_DERIVED/GENERATED/UNKNOWN/CONFIG），
    绝不把 generated 标成 measured。
  - matrix viscosity / φmax / intrinsic viscosity / 幂律参数只来自用户输入、handbook、
    config 默认表；缺失即返回 INSUFFICIENT_INPUT，不填造数值。
  - overall_status 枚举：FEASIBLE_UNDER_MODEL / HIGH_PROCESSABILITY_RISK /
    CONSTRAINT_VIOLATION / INSUFFICIENT_INPUT / OUTSIDE_MODEL_DOMAIN，
    外加 fidelity audit 引入的 LOW_FIDELITY_MODEL_MISMATCH（低保真 mixing/bound 不符，
    非硬违反）。
"""
from .candidate import new_candidate, filler, matrix
from .config import PROVENANCE_VALUES
from .packing import evaluate_packing
from .viscosity import evaluate_viscosity
from .blt import evaluate_blt
from .thermal_resistance import evaluate_thermal_resistance
from .evaluate import evaluate_candidate
from .parse_candidate import parse_candidate

__all__ = [
    "new_candidate", "filler", "matrix", "PROVENANCE_VALUES",
    "evaluate_packing", "evaluate_viscosity", "evaluate_blt",
    "evaluate_thermal_resistance", "evaluate_candidate", "parse_candidate",
]
