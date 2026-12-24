# -*- coding: utf-8 -*-
"""Tool C —— evaluate_blt（幂律挤压流动 BLT / DTS 类模型）。

模型：幂律流体在两平行圆盘间等常力/常压挤压，起始厚度 h0，t 时刻厚度 h(t)：

    h(t) = [ h0^(-2/n) + (2/n)·(2F/(3π·K·R⁴))^(1/n) · t ]^(-n/2)

  其中 F 法向力(N)、R 盘半径(m)、K 稠度系数(Pa·sⁿ)、n 幂律指数。
  n=1 时退化到牛顿 Stefan 方程（K 即粘度 η）：

    h(t) = h0 / sqrt(1 + (4F·t·h0²)/(3π·η·R⁴))

单调性（正是单元测试要验证的）：
  - 压力/力 F ↑ → BLT 不增加（变薄）
  - 施加时间 t ↑ → BLT 不增加（变薄）
  - 粘度/稠度 ↑ → BLT 不会更快变薄（更厚）

输入缺参 → INSUFFICIENT_INPUT。rheology_params 提供 viscosity_pa_s（牛顿）
或 (K, n)（幂律）；只来自用户输入/config，不填造。
"""
import math

from . import config as C


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _resolve_force(assembly):
    """法向力 F(N)：优先 force_n；否则 pressure_mpa × 圆盘面积。"""
    fn = _num(assembly.get("force_n"))
    if fn is not None:
        return fn, "force_n 直接给定"
    p = _num(assembly.get("pressure_mpa"))
    r = _num(assembly.get("radius_mm"))
    if p is not None and r is not None:
        R = r / 1000.0
        return p * 1e6 * math.pi * R * R, "pressure_mpa × πR² 换算"
    return None, None


def _resolve_radius(assembly):
    """盘半径 R(m)：优先 radius_mm；否则由 area_mm2 反推。"""
    r = _num(assembly.get("radius_mm"))
    if r is not None:
        return r / 1000.0, "radius_mm 直接给定"
    a = _num(assembly.get("area_mm2"))
    if a is not None:
        return math.sqrt(a / math.pi) / 1000.0, "area_mm2 反推半径"
    return None, None


def evaluate_blt(candidate, assembly_conditions, rheology_params):
    assembly = assembly_conditions or {}
    rheo = rheology_params or {}

    # ── input provenance（audit 第 6 条）───────────────────────────────
    # 若 assembly/rheology 来自 synthetic benchmark config，调用方必须显式
    # 标注 input_provenance=SYNTHETIC；真实 case 缺这些参数 → INSUFFICIENT_INPUT，
    # 绝不借 synthetic 默认值补齐。
    asm_prov = assembly.get("input_provenance")
    rheo_prov = rheo.get("input_provenance")
    input_provenance = None
    provs = [p for p in (asm_prov, rheo_prov) if p]
    if provs:
        input_provenance = "+".join(dict.fromkeys(provs))  # 去重保留顺序

    assumptions = [
        "幂律挤压流动，两平行圆盘，等常力/常压，等温，无固化（挤压期间材料不凝胶）",
        "薄膜润滑假设（h0 << R，h << R）；无滑移边界",
        "n=1 时退化为牛顿 Stefan 方程",
        "幂律参数在挤压对应剪切率范围内有效",
    ]

    # 几何 / 厚度
    h0_um = _num(assembly.get("initial_thickness_um"))
    R, R_note = _resolve_radius(assembly)
    # 力
    F, F_note = _resolve_force(assembly)
    t = _num(assembly.get("application_time_s"))

    # 流变：粘度（牛顿）或 (K, n)（幂律）
    viscosity = _num(rheo.get("viscosity_pa_s"))
    K = _num(rheo.get("K"))
    n = _num(rheo.get("n"))

    missing = []
    if h0_um is None:
        missing.append("initial_thickness_um")
    if R is None:
        missing.append("radius_mm (or area_mm2)")
    if F is None:
        missing.append("force_n (or pressure_mpa+radius_mm)")
    if t is None:
        missing.append("application_time_s")

    if K is not None and n is not None:
        model = "power_law"
    elif viscosity is not None:
        K, n = viscosity, 1.0
        model = "newtonian"
    else:
        missing.append("rheology (viscosity_pa_s 或 K+n)")
        model = None

    result = {
        "predicted_blt_um": None,
        "model": model,
        "input_provenance": input_provenance,
        "validity_domain": "薄膜润滑 h0/h << 1、等温、无固化、幂律有效剪切率域",
        "required_inputs_missing": missing,
        "assumptions": assumptions,
        "status": None,
    }
    if R_note:
        assumptions.append("半径：%s" % R_note)
    if F_note:
        assumptions.append("法向力：%s" % F_note)
    if input_provenance:
        assumptions.append("input_provenance = %s" % input_provenance)

    if missing:
        result["status"] = C.STATUS_INSUFFICIENT
        return result

    # 负 / 不可能值
    if h0_um <= 0:
        result["status"] = C.STATUS_OUTSIDE
        result["required_inputs_missing"] = ["initial_thickness_um <= 0"]
        return result
    if F <= 0:
        result["status"] = C.STATUS_OUTSIDE
        result["required_inputs_missing"] = ["force/pressure <= 0"]
        return result
    if t < 0:
        result["status"] = C.STATUS_OUTSIDE
        result["required_inputs_missing"] = ["application_time_s < 0"]
        return result
    if K is None or n is None or n <= 0 or K <= 0:
        result["status"] = C.STATUS_OUTSIDE
        result["required_inputs_missing"] = ["invalid rheology (K<=0 or n<=0)"]
        return result

    h0 = h0_um / 1e6
    # 薄膜润滑检查（h0 << R）：h0/R ≥ 0.1 时模型精度下降，作为警告记录
    if R > 0 and h0 / R >= 0.1:
        assumptions.append("警告：h0/R=%.3g ≥ 0.1，薄膜假设不严格，结果仅供参考" % (h0 / R))

    term = (2.0 * F) / (3.0 * math.pi * K * R ** 4)
    if term <= 0:
        result["status"] = C.STATUS_OUTSIDE
        return result
    h = math.pow(h0 ** (-2.0 / n) + (2.0 / n) * math.pow(term, 1.0 / n) * t, -n / 2.0)
    result["predicted_blt_um"] = h * 1e6
    result["status"] = C.STATUS_FEASIBLE
    return result
