# -*- coding: utf-8 -*-
"""_reuse.py —— 复用 knowledge_graph/GPU专利 里已有的物理层 / 验证层。

不改动原有文件，只在 import 时把它们挂到 sys.path 并 re-export：
  derive_physics     —— handbook 查表 / 材料匹配 / k_effective / φmax
  physics_verifier   —— 硬约束 R1–R6（verify + check_*）

模块级只读缓存（import 时加载一次）：
  _canon_info / _candidates  —— handbook 材料
  _morph                      —— handbook 形貌 (morphology, packing_state) -> φmax / A
  _extras                     —— 导电性 / 耐温上限 / 熔点
"""
import os
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_GPU = _HERE.parent / "knowledge_graph" / "GPU专利"
if str(_GPU) not in sys.path:
    sys.path.insert(0, str(_GPU))

import derive_physics as _dp       # noqa: E402
import physics_verifier as _pv     # noqa: E402

load_handbook_materials = _dp.load_handbook_materials
load_handbook_morphology = _dp.load_handbook_morphology
match_material = _dp.match_material
k_effective = _dp.k_effective

load_material_extras = _pv.load_material_extras
verify = _pv.verify
check_r1 = _pv.check_r1
check_r2 = _pv.check_r2
check_r2b = _pv.check_r2b
check_r3 = _pv.check_r3
check_r4 = _pv.check_r4
check_r5 = _pv.check_r5
check_r6 = _pv.check_r6

# 模块级只读缓存
_canon_info, _candidates = load_handbook_materials()
_morph = load_handbook_morphology()
_extras = load_material_extras()
