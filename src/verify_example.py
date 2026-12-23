"""Runnable example demonstrating the TIMAgent reference physics utilities
on the public benchmark parameters in benchmark/public_parameters.json.
"""

from __future__ import annotations

import json
from pathlib import Path

from physics_equations import (
    accept_revision,
    bulk_thermal_resistance,
    compute_composition_fractions,
    feasible_filler_window,
    krieger_dougherty_viscosity,
    solve_masses_from_volume_fractions,
    squeeze_flow_blt_um,
)


def main() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    params = json.loads((repo_root / "benchmark" / "public_parameters.json").read_text(encoding="utf-8"))

    # Demonstrate pre-generation thermal & rheological window screening across sample tasks
    for task_id in ("UG-05", "US-06", "UP-04"):
        task = params[task_id]
        phi_min = task["window"][0] / 100.0
        phi_max = task["window"][1] / 100.0
        lo, hi, feasible = feasible_filler_window(
            phi_min=phi_min,
            phi_max=phi_max,
            eta_r_max=task["limit"],
            phi_m=task["pm"],
            intrinsic_viscosity=task["eta"],
        )

        th = task["thermal"]
        if "h0" in th:
            blt = squeeze_flow_blt_um(
                h0_um=th["h0"],
                load_n=th["F"],
                hold_time_s=th["t"],
                apparent_viscosity_pa_s=th["mu"],
                radius_mm=th["r"],
            )
        else:
            blt = float(th["fixed"])
        r_bulk = bulk_thermal_resistance(blt, th["k"])

        print(
            f"[{task_id}] Feasible filler window: [{lo*100:.2f}%, {hi*100:.2f}%] "
            f"(feasible={feasible}) | BLT={blt:.2f} um | R_bulk={r_bulk:.2f} mm^2*K/W"
        )

    # Demonstrate inverse mass solving and composition recalculation on UP-04
    up04 = params["UP-04"]
    target_x = {"AlN": 0.25, "ZnO": 0.25, "硅胶基料": 0.50}
    masses = solve_masses_from_volume_fractions(target_x, up04["rho"], batch_mass_g=up04["total"])
    comp = compute_composition_fractions(masses, up04["rho"], up04["fillers"])
    eta_r = krieger_dougherty_viscosity(comp["filler_volume_fraction"], up04["pm"], up04["eta"])
    print(
        f"\n[UP-04 Example] Total mass={comp['total_mass_g']:.3f} g | "
        f"phi={comp['filler_volume_fraction']*100:.2f} vol% | eta_r={eta_r:.2f} (limit <= {up04['limit']})"
    )

    # Demonstrate revision acceptance rule (Eq. 8)
    s0 = {"H1": "FAIL", "H2": "FAIL", "H3": "PASS", "H4": "PASS"}
    s1 = {"H1": "PASS", "H2": "PASS", "H3": "PASS", "H4": "PASS"}
    print(f"[Acceptance Rule] Accept Y(1)? {accept_revision(s0, s1)}")


if __name__ == "__main__":
    main()
