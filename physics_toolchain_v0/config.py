# -*- coding: utf-8 -*-
"""config.py —— Physics Toolchain v0 常量与 config 默认值。

所有 config 默认值（尤其是 matrix viscosity、幂律参数）都显式标注
source=CONFIG，属于「典型量级」，不是针对某个具体 candidate 的实测值。
用户输入 / handbook 证据优先于 config 默认；config 只是最后兜底，且绝不冒充 MEASURED。
"""

# ── provenance 枚举（Candidate 每个数值/材料字段必须带）──────────────
PROVENANCE_MEASURED = "MEASURED"
PROVENANCE_EVIDENCE_DERIVED = "EVIDENCE_DERIVED"
PROVENANCE_GENERATED = "GENERATED"
PROVENANCE_UNKNOWN = "UNKNOWN"
PROVENANCE_CONFIG = "CONFIG"          # 来自本工具链 config 默认表

PROVENANCE_VALUES = {
    PROVENANCE_MEASURED,
    PROVENANCE_EVIDENCE_DERIVED,
    PROVENANCE_GENERATED,
    PROVENANCE_UNKNOWN,
    PROVENANCE_CONFIG,
}

# ── overall_status 枚举 ────────────────────────────────────────────────
STATUS_FEASIBLE = "FEASIBLE_UNDER_MODEL"
STATUS_HIGH_RISK = "HIGH_PROCESSABILITY_RISK"
STATUS_VIOLATION = "CONSTRAINT_VIOLATION"
STATUS_INSUFFICIENT = "INSUFFICIENT_INPUT"
STATUS_OUTSIDE = "OUTSIDE_MODEL_DOMAIN"
# 低保真导热 mixing/bound 模型与声称不符（非硬违反，也不覆盖 MEASURED）。
# 不并入 CONSTRAINT_VIOLATION；这是 fidelity audit 引入的独立信号。
STATUS_LOW_FIDELITY = "LOW_FIDELITY_MODEL_MISMATCH"
STATUS_PACKING_PROXY_MISMATCH = "PACKING_PROXY_MISMATCH_WITH_MEASURED_FEASIBILITY"

# ── Krieger–Dougherty 固有粘度 [η] ───────────────────────────────────
# 球形（Einstein）固有粘度；高长径比形貌（platelet/flake/fiber/whisker）
# 用 handbook_morphology 的 shape_factor_A 近似（在 viscosity.py 里选择）。
INTRINSIC_VISCOSITY_SPHERE = 2.5

# ── 工艺性风险分级阈值（φ/φmax 与相对粘度）─────────────────────────
PHI_RATIO_LOW = 0.60       # r < 0.60  → 低风险，易加工
PHI_RATIO_MODERATE = 0.85  # 0.60 ≤ r < 0.85 → 中风险
                           # 0.85 ≤ r < 1.0 → 高风险
ETA_REL_HIGH = 100.0       # 相对粘度 > 100 → 高风险

# ── matrix viscosity config 默认表（典型量级，source=CONFIG，非实测）──
# key 为 handbook material_class。只为「常见液体基体」类给量级默认；
# 固态/歧义类（polymer 涵盖 PI/PVA 固体与 PIB 高粘）不给默认，缺参即 INSUFFICIENT_INPUT。
MATRIX_VISCOSITY_DEFAULTS = {
    # material_class: (typical_pa_s, note)
    "silicone": (0.35, "典型低粘硅油/硅橡胶基体（未固化），量级默认，非实测"),
    "epoxy": (1.0, "典型未固化环氧，量级默认，非实测"),
    "polyurethane": (2.0, "典型 PU 预聚体，量级默认，非实测"),
    "acrylate": (0.5, "典型丙烯酸酯，量级默认，非实测"),
    "wax": (0.05, "典型石蜡熔体，量级默认，非实测"),
}
