# -*- coding: utf-8 -*-
"""evaluate.py —— 统一编排 evaluate_candidate → PhysicsEvaluation。

流程：Tool A(packing) → Tool B(viscosity) → Tool C(blt) → Tool D(thermal_resistance)，
外加 physics_verifier.verify 的硬约束 R1–R6，汇总为 PhysicsEvaluation。

overall_status 判定优先级（第一版只允许 5 个枚举值）：
  1. 任一硬约束 violated(hard)            → CONSTRAINT_VIOLATION
  2. 任一工具 INSUFFICIENT_INPUT           → INSUFFICIENT_INPUT
  3. 任一工具 OUTSIDE_MODEL_DOMAIN         → OUTSIDE_MODEL_DOMAIN
  4. 工艺性高风险（粘度/堆积）              → HIGH_PROCESSABILITY_RISK
  5. 其余                                  → FEASIBLE_UNDER_MODEL

matrix viscosity 来源顺序（绝不生成后冒充实测）：
  1. candidate.matrix.viscosity_if_known（带 provenance）
  2. context.matrix_viscosity_pa_s（用户输入）
  3. config 默认表（source=CONFIG，仅常见液体基体类）
"""
from . import _reuse, config as C
from . import resolve
from .packing import evaluate_packing
from .viscosity import evaluate_viscosity
from .blt import evaluate_blt
from .thermal_resistance import evaluate_thermal_resistance

# ── 规则分类（fidelity audit）──────────────────────────────────────
# 硬约束（几何/材料/工艺事实）：R1 φ>0.90 堆积不可能、R3 绝缘、R4 工艺窗、R6 粒径-间隙。
# 模型界（导热 mixing/bound，输入为 handbook 低保真值）：
#   R2/R2b/R5/R2b_exact —— 属于 LOW_FIDELITY_MODEL_MISMATCH，不是硬违反，
#   绝不据此产生 CONSTRAINT_VIOLATION，也绝不覆盖 MEASURED 的 claimed_k。
HARD_RULES = {"R1", "R3", "R4", "R6"}
MODEL_BOUND_RULES = {"R2", "R2b", "R5", "R2b_exact"}
LOW_FIDELITY_MODEL_MISMATCH = "LOW_FIDELITY_MODEL_MISMATCH"


def resolve_matrix_viscosity(candidate, context):
    """返回 (viscosity_pa_s, provenance, note)。"""
    mx = candidate.get("matrix", {})
    v = mx.get("viscosity_if_known")
    if v is not None:
        prov = mx.get("viscosity_provenance") or C.PROVENANCE_UNKNOWN
        return float(v), prov, "candidate.matrix.viscosity_if_known"
    ctx_v = context.get("matrix_viscosity_pa_s")
    if ctx_v is not None:
        prov = context.get("matrix_viscosity_provenance") or C.PROVENANCE_CONFIG
        return float(ctx_v), prov, "context.matrix_viscosity_pa_s"
    matrix_canon, _ = resolve.match(candidate)
    mclass = resolve.material_info(matrix_canon).get("material_class") \
        if resolve.material_info(matrix_canon) else None
    default = C.MATRIX_VISCOSITY_DEFAULTS.get(mclass) if mclass else None
    if default:
        return default[0], C.PROVENANCE_CONFIG, "config 默认表(%s): %s" % (mclass, default[1])
    return None, None, "无 matrix viscosity 来源"


def evaluate_candidate(candidate, context=None):
    context = context or {}
    requirement = context.get("requirement") or {}

    # ── matrix viscosity ──
    mv, mv_prov, mv_note = resolve_matrix_viscosity(candidate, context)

    # ── Tool A / B / C / D ──
    packing = evaluate_packing(candidate)
    viscosity = evaluate_viscosity(candidate, mv, mv_prov)

    # BLT 流变：优先 context.rheology_params（幂律或粘度）；否则回退到
    # Tool B 得到的「悬浮液粘度」作牛顿流变（B→C 链式）。
    # 回退得到的悬浮液粘度是 SCREENING_PROXY（见 viscosity.py），据此算出的
    # BLT 其流变 provenance 也标记为 SCREENING_PROXY。
    rheo = dict(context.get("rheology_params") or {})
    if not (rheo.get("K") is not None or rheo.get("viscosity_pa_s") is not None):
        susp = viscosity.get("suspension_viscosity_pa_s")
        if susp is not None:
            rheo = {"viscosity_pa_s": susp,
                    "input_provenance": viscosity.get("suspension_viscosity_fidelity")}
    blt = evaluate_blt(candidate, context.get("assembly_conditions"), rheo)
    thermal = evaluate_thermal_resistance(candidate, blt)

    # ── 硬约束 R1–R6 ──
    matrix_canon, filler_canons = resolve.match(candidate)
    phi, _, _, _ = resolve.resolve_phi(candidate, filler_canons)
    phi_max, _, _ = resolve.resolve_phi_max(candidate, filler_canons)
    pcand = resolve.to_physics_candidate(candidate, phi, phi_max, filler_canons)
    verdict = _reuse.verify(pcand, requirement, evidence=[])

    hard_violations = []
    model_bound_mismatches = []
    warnings = []

    # claimed_k 是否 MEASURED：若是，低保真 mixing rule 绝不覆盖 measured 值。
    claimed_measured = candidate.get("claimed_k_provenance") == C.PROVENANCE_MEASURED

    for ch in verdict["checks"]:
        if ch["status"] != "violated":
            if ch["status"] == "unknown":
                warnings.append({"rule_id": ch["rule_id"], "severity": "unknown",
                                 "detail": ch["detail"]})
            continue
        rule_id = ch["rule_id"]
        if rule_id in HARD_RULES and ch["severity"] == "hard":
            hard_violations.append({"rule_id": rule_id, "severity": "hard",
                                    "detail": ch["detail"], "source": ch.get("source")})
        elif rule_id in MODEL_BOUND_RULES:
            # 低保真导热 mixing/bound 判定：绝不作为硬违反，也绝不覆盖 MEASURED。
            if claimed_measured:
                warnings.append({"rule_id": rule_id, "severity": "model-bound-ignored",
                                 "detail": ("claimed_k 为 MEASURED，低保真模型判定的 "
                                            + ch["detail"] + " 不覆盖实测值，仅记录")})
            else:
                model_bound_mismatches.append({
                    "rule_id": rule_id, "severity": "model-bound",
                    "detail": ch["detail"], "source": ch.get("source"),
                    "fidelity": LOW_FIDELITY_MODEL_MISMATCH,
                })
        else:
            warnings.append({"rule_id": rule_id, "severity": "soft",
                             "detail": ch["detail"]})

    # ── R2b_exact：多填料精确并联上界（Σ φ_i·k_i + φ_m·k_matrix）──
    # 当 per-filler loading + 密度齐备时，比 physics_verifier 的单 k_filler_eff
    # 并联界更严。这是低保真 mixing/bound 判定：只能产生 LOW_FIDELITY_MODEL_MISMATCH，
    # 绝不产生 CONSTRAINT_VIOLATION，也绝不覆盖 MEASURED 的 claimed_k。
    vols = resolve.resolve_filler_vol_fractions(candidate)
    if not vols["missing"] and vols["fillers"]:
        k_fillers = [resolve.filler_k_eff(canon, f)
                     for f, canon in zip(candidate.get("fillers", []), filler_canons)]
        k_matrix = resolve.matrix_k(matrix_canon)
        if all(k is not None for k in k_fillers) and k_matrix is not None \
                and vols["matrix"] is not None:
            upper_exact = sum(phi_i * k_i for phi_i, k_i in zip(vols["fillers"], k_fillers)) \
                + vols["matrix"] * k_matrix
            k_claim = candidate.get("claimed_k")
            if k_claim is not None and k_claim > upper_exact:
                if claimed_measured:
                    warnings.append({
                        "rule_id": "R2b_exact", "severity": "model-bound-ignored",
                        "detail": ("声称导热 %.2f W/mK 超过多填料精确并联上界 %.2f W/mK "
                                   "(Σφ_i·k_i + φ_m·k_matrix)，但 claimed_k 为 MEASURED，"
                                   "低保真模型不覆盖实测值，仅记录"
                                   % (k_claim, upper_exact)),
                    })
                else:
                    model_bound_mismatches.append({
                        "rule_id": "R2b_exact", "severity": "model-bound",
                        "detail": ("声称导热 %.2f W/mK 超过多填料精确并联上界 %.2f W/mK "
                                   "(Σφ_i·k_i + φ_m·k_matrix)" % (k_claim, upper_exact)),
                        "source": "generated",
                        "fidelity": LOW_FIDELITY_MODEL_MISMATCH,
                    })
            else:
                warnings.append({
                    "rule_id": "R2b_exact", "severity": "pass",
                    "detail": "声称导热 ≤ 精确并联上界 %.2f W/mK" % upper_exact,
                })

    # ── BLT 粒径下限警告：纯挤压模型不设粒径下限，预测 BLT 可能低于最大粒径 ──
    from .candidate import max_particle_size_um
    pblt = blt.get("predicted_blt_um")
    max_ps = max_particle_size_um(candidate)
    if pblt is not None and max_ps is not None and pblt < max_ps:
        warnings.append({
            "rule_id": "BLT_particle_floor",
            "severity": "soft",
            "detail": ("纯挤压模型预测 BLT=%.1f µm 低于最大填料粒径 %.1f µm；"
                       "真实 BLT 受大颗粒顶住，物理上以粒径为下限（见 R6），"
                       "预测值仅作下界参考" % (pblt, max_ps)),
        })

    # ── missing_inputs 汇总 ──
    missing = []
    for tool in (packing, viscosity, blt, thermal):
        for m in tool.get("missing", []):
            if m not in missing:
                missing.append(m)

    # ── processability 摘要 ──
    if viscosity.get("status") == C.STATUS_OUTSIDE:
        processability = "unprocessable"
    elif viscosity.get("processability_risk") is not None:
        processability = viscosity["processability_risk"]
    elif packing.get("packing_risk") is not None:
        processability = packing["packing_risk"]
    else:
        processability = "undetermined"

    # ── overall_status ──
    # 优先级：硬约束(几何/材料/工艺事实) > 模型域外 > 缺输入 >
    #        低保真模型不符(LOW_FIDELITY_MODEL_MISMATCH) > 工艺性高风险 > 可行。
    # 低保真导热 mixing/bound 不符绝不升级为 CONSTRAINT_VIOLATION。
    # （φ≥φmax / K-D 发散属于「模型域外」，优先于其连带导致的 BLT 缺流变参数）
    if hard_violations:
        overall = C.STATUS_VIOLATION
    elif C.STATUS_OUTSIDE in (packing.get("status"), viscosity.get("status"),
                              blt.get("status"), thermal.get("status")):
        # 真实制备并 measured 的候选：低保真 packing proxy 声称 φ>φmax 时，不判
        # OUTSIDE_MODEL_DOMAIN，而是 PACKING_PROXY_MISMATCH_WITH_MEASURED_FEASIBILITY
        #（真实实验事实优先于低保真 proxy，audit 第 4 条）。
        if claimed_measured and packing.get("status") == C.STATUS_OUTSIDE:
            overall = C.STATUS_PACKING_PROXY_MISMATCH
        else:
            overall = C.STATUS_OUTSIDE
    elif missing:
        overall = C.STATUS_INSUFFICIENT
    elif model_bound_mismatches:
        overall = C.STATUS_LOW_FIDELITY
    elif viscosity.get("processability_risk") == "high" or \
            (packing.get("phi_over_phi_max") is not None and
             packing["phi_over_phi_max"] >= C.PHI_RATIO_MODERATE):
        overall = C.STATUS_HIGH_RISK
    else:
        overall = C.STATUS_FEASIBLE

    return {
        "candidate_id": candidate.get("candidate_id"),
        "thermal_conductivity": candidate.get("claimed_k"),
        "thermal_conductivity_source": candidate.get("claimed_k_provenance"),
        "packing": packing,
        "viscosity": viscosity,
        "processability": processability,
        "blt": blt,
        "thermal_resistance": thermal,
        "hard_constraint_violations": hard_violations,
        "model_bound_mismatches": model_bound_mismatches,
        "warnings": warnings,
        "missing_inputs": missing,
        "overall_status": overall,
        "matrix_viscosity_source": mv_note,
    }
