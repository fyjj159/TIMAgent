# -*- coding: utf-8 -*-
"""parse_candidate.py —— Round-0 文本答案 → 结构化 Candidate。

把 Direct LLM 的文本答案解析成 Candidate。规则：
  - 能可靠解析的字段 → 填入，provenance = GENERATED（答案「提出」的，非实测）。
  - 无法可靠解析的字段 → 留 None，provenance = UNKNOWN，绝不补造数值。
  - 材料身份 / 用量 / 声称导热都来自文本，本质是 generated；handbook 查表得到的
    k_eff/density/φmax 是 EVIDENCE_DERIVED（在 resolve.py 内部标注）。

本解析器是 best-effort 正则 + handbook 别名扫描，不调用 LLM。
"""
import re

from . import _reuse, config as C
from .candidate import new_candidate, filler, matrix

MATRIX_CLASSES = {"silicone", "epoxy", "polymer", "polyurethane", "acrylate",
                  "wax", "polyisobutylene"}

_RE_K = re.compile(
    r"(\d+(?:\.\d+)?)\s*(?:W\s*[/·]?\s*(?:m\s*[-·]?\s*K|mK)|W\s*m\s*-\s*1\s*K\s*-?\s*1)",
    re.IGNORECASE)
_RE_LOADING = re.compile(r"(\d+(?:\.\d+)?)\s*(wt\.?\s*%|vol\.?\s*%|质量%|重量%|体积%)",
                         re.IGNORECASE)
_RE_SIZE = re.compile(r"(\d+(?:\.\d+)?)\s*(µm|μm|um|nm|micron|微米|纳米)", re.IGNORECASE)
_RE_TEMP = re.compile(r"(\d+(?:\.\d+)?)\s*(?:°C|℃|摄氏度|C\b)", re.IGNORECASE)

_MORPH_WORDS = [
    ("platelet", "platelet"), ("片状", "platelet"), ("platelet-like", "platelet"),
    ("fiber", "fiber"), ("纤维", "fiber"), ("fibrous", "fiber"),
    ("flake", "flake"), ("片层", "flake"),
    ("spherical", "spherical"), ("球形", "spherical"), ("球状", "spherical"),
    ("irregular", "irregular"), ("不规则", "irregular"), ("angular", "angular"),
    ("whisker", "whisker"), ("晶须", "whisker"),
]

_TREAT_WORDS = ["silane", "functionalized", "grafted", "surface-modified",
                "surface treated", "treated", "modified", "改性", "硅烷", "表面处理",
                "偶联剂", "coating", "coated"]


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _find_materials(text):
    """扫描 handbook 别名，返回 [(canon, material_class)]，按出现顺序去重。"""
    low = text.lower()
    found = []
    seen = set()
    for cand in _reuse._candidates:
        key = cand["key"]
        if cand["short"]:
            if re.search(r"\b" + re.escape(key) + r"\b", low):
                pass
            else:
                continue
        else:
            if key not in low:
                continue
        canon = cand["canon"]
        if canon in seen:
            continue
        seen.add(canon)
        info = _reuse._canon_info.get(canon, {})
        found.append((canon, info.get("material_class", "")))
    return found


def _classify(found):
    """区分 matrix 与 fillers。返回 (matrix_canon, [filler_canon])。"""
    matrix_canon = None
    filler_canons = []
    for canon, mclass in found:
        if mclass in MATRIX_CLASSES and matrix_canon is None:
            matrix_canon = canon
        elif mclass not in MATRIX_CLASSES and mclass != "gas" and mclass != "void":
            filler_canons.append(canon)
    return matrix_canon, filler_canons


def _parse_loading(text):
    m = _RE_LOADING.search(text)
    if not m:
        return None, None
    val = _num(m.group(1))
    unit = m.group(2).replace(" ", "").lower()
    if "wt" in unit or "质量" in unit or "重量" in unit:
        unit = "wt%"
    elif "vol" in unit or "体积" in unit:
        unit = "vol%"
    return val, unit


def _parse_morphology(text):
    low = text.lower()
    for word, morph in _MORPH_WORDS:
        if word in low:
            return morph
    return None


def _parse_size(text):
    m = _RE_SIZE.search(text)
    if not m:
        return None
    val = _num(m.group(1))
    unit = m.group(2).lower()
    if unit in ("nm", "纳米"):
        return val / 1000.0
    return val


def _parse_temp(text):
    m = _RE_TEMP.search(text)
    return _num(m.group(1)) if m else None


def _parse_surface_treatment(text):
    low = text.lower()
    for w in _TREAT_WORDS:
        if w in low:
            return w
    return None


def _parse_process(text):
    low = text.lower()
    proc = {"mixing": None, "degassing": None, "pressing": None,
            "curing": None, "cure_temp_c": _parse_temp(text)}
    if any(w in low for w in ("mix", "混合", "搅拌", "blend", "stir")):
        proc["mixing"] = "mixing"
    if any(w in low for w in ("degas", "脱泡", "脱气", "真空", "vacuum", "defoam")):
        proc["degassing"] = "degassing"
    if any(w in low for w in ("press", "压合", "压制", "热压", "hot press")):
        proc["pressing"] = "pressing"
    if any(w in low for w in ("cure", "固化", "交联", "硫化", "vulcan")):
        proc["curing"] = "curing"
    return proc


def parse_candidate(text, candidate_id):
    """文本答案 → Candidate。解析不到的字断留 None，绝不填造。"""
    k = _num(_RE_K.search(text).group(1)) if _RE_K.search(text) else None

    found = _find_materials(text)
    matrix_canon, filler_canons = _classify(found)

    load_val, load_unit = _parse_loading(text)
    size = _parse_size(text)
    morph = _parse_morphology(text)
    treat = _parse_surface_treatment(text)
    proc = _parse_process(text)

    mx = matrix(material=matrix_canon,
                provenance=C.PROVENANCE_GENERATED if matrix_canon else C.PROVENANCE_UNKNOWN)

    fillers = []
    for canon in filler_canons:
        fillers.append(filler(
            material=canon,
            morphology=morph,
            particle_size_um=size,
            provenance=C.PROVENANCE_GENERATED,
        ))

    total_loading = {
        "value": load_val, "unit": load_unit,
        "provenance": C.PROVENANCE_GENERATED if load_val is not None else C.PROVENANCE_UNKNOWN,
    }

    cand = new_candidate(
        candidate_id=candidate_id,
        matrix=mx,
        fillers=fillers,
        total_loading=total_loading,
        surface_treatment=treat,
        process=proc,
        claimed_k=k,
        claimed_k_provenance=C.PROVENANCE_GENERATED if k is not None else C.PROVENANCE_UNKNOWN,
    )
    return cand
