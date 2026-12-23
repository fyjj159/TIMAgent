"""Standalone reference implementations of the classical physical equations
and revision acceptance criteria used in TIMAgent (Sections 2.3 and 2.4).

Standard library only; no external dependencies or model calls.
"""

from __future__ import annotations

import math
from typing import Dict, Iterable, Mapping, Optional, Tuple


def compute_composition_fractions(
    masses_g: Mapping[str, float],
    densities_g_cm3: Mapping[str, float],
    filler_names: Iterable[str],
) -> Dict[str, object]:
    """Equation (1): Convert component masses to volumes, volume fractions,
    mass fractions, and total filler volume fraction under additive volumes.
    """
    if not masses_g:
        raise ValueError("masses_g must be non-empty.")

    total_mass = sum(masses_g.values())
    if total_mass <= 0:
        raise ValueError("Total batch mass must be positive.")

    volumes: Dict[str, float] = {}
    for name, mass in masses_g.items():
        if mass < 0:
            raise ValueError(f"Negative mass for component '{name}'.")
        rho = densities_g_cm3[name]
        if rho <= 0:
            raise ValueError(f"Density for component '{name}' must be positive.")
        volumes[name] = mass / rho

    total_volume = sum(volumes.values())
    if total_volume <= 0:
        raise ValueError("Total batch volume must be positive.")

    mass_fractions = {k: v / total_mass for k, v in masses_g.items()}
    vol_fractions = {k: v / total_volume for k, v in volumes.items()}
    filler_set = set(filler_names)
    phi_filler = sum(v for k, v in vol_fractions.items() if k in filler_set)

    return {
        "total_mass_g": total_mass,
        "total_volume_cm3": total_volume,
        "volumes_cm3": volumes,
        "mass_fractions": mass_fractions,
        "volume_fractions": vol_fractions,
        "filler_volume_fraction": phi_filler,
    }


def krieger_dougherty_viscosity(
    phi: float,
    phi_m: float,
    intrinsic_viscosity: float,
) -> float:
    """Equation (2): Krieger-Dougherty relative viscosity model."""
    if not (0.0 <= phi < phi_m):
        raise ValueError(f"phi={phi} outside model domain [0, phi_m={phi_m}).")
    if intrinsic_viscosity <= 0 or phi_m <= 0:
        raise ValueError("phi_m and intrinsic_viscosity must be positive.")
    return (1.0 - phi / phi_m) ** (-intrinsic_viscosity * phi_m)


def max_filler_from_viscosity(
    eta_r_max: float,
    phi_m: float,
    intrinsic_viscosity: float,
) -> float:
    """Equation (3): Maximum filler volume fraction permitted by eta_r <= eta_r_max."""
    if eta_r_max < 1.0:
        raise ValueError("eta_r_max must be >= 1.0.")
    if intrinsic_viscosity <= 0 or phi_m <= 0:
        raise ValueError("phi_m and intrinsic_viscosity must be positive.")
    return phi_m * (1.0 - eta_r_max ** (-1.0 / (intrinsic_viscosity * phi_m)))


def feasible_filler_window(
    phi_min: float,
    phi_max: float,
    eta_r_max: float,
    phi_m: float,
    intrinsic_viscosity: float,
) -> Tuple[float, float, bool]:
    """Equation (4): Effective feasible filler volume fraction window."""
    phi_rheo = max_filler_from_viscosity(eta_r_max, phi_m, intrinsic_viscosity)
    upper = min(phi_max, phi_rheo)
    return phi_min, upper, phi_min <= upper


def squeeze_flow_blt_um(
    h0_um: float,
    load_n: float,
    hold_time_s: float,
    apparent_viscosity_pa_s: float,
    radius_mm: float,
) -> float:
    """Equation (5): Isothermal Newtonian parallel-disk squeeze-flow BLT (um)."""
    if min(h0_um, load_n, hold_time_s, apparent_viscosity_pa_s, radius_mm) <= 0:
        raise ValueError("All squeeze-flow parameters must be positive.")
    h0_m = h0_um * 1e-6
    r_m = radius_mm * 1e-3
    denom = 1.0 + (4.0 * load_n * hold_time_s * (h0_m ** 2)) / (
        3.0 * math.pi * apparent_viscosity_pa_s * (r_m ** 4)
    )
    h_m = h0_m / math.sqrt(denom)
    return h_m * 1e6


def bulk_thermal_resistance(blt_um: float, k_w_mk: float) -> float:
    """Equation (6): Area-normalized bulk thermal resistance (mm^2*K/W)."""
    if blt_um <= 0 or k_w_mk <= 0:
        raise ValueError("blt_um and k_w_mk must be positive.")
    return blt_um / k_w_mk


def solve_masses_from_volume_fractions(
    target_vol_fractions: Mapping[str, float],
    densities_g_cm3: Mapping[str, float],
    batch_mass_g: Optional[float] = None,
    batch_volume_cm3: Optional[float] = None,
) -> Dict[str, float]:
    """Equation (7): Compute component masses from normalized target volume fractions."""
    if (batch_mass_g is None) == (batch_volume_cm3 is None):
        raise ValueError("Specify exactly one of batch_mass_g or batch_volume_cm3.")
    total_x = sum(target_vol_fractions.values())
    if total_x <= 0:
        raise ValueError("Sum of target volume fractions must be positive.")
    norm_x = {k: v / total_x for k, v in target_vol_fractions.items()}

    if batch_mass_g is not None:
        denom = sum(norm_x[k] * densities_g_cm3[k] for k in norm_x)
        return {k: batch_mass_g * (norm_x[k] * densities_g_cm3[k]) / denom for k in norm_x}

    assert batch_volume_cm3 is not None
    return {k: batch_volume_cm3 * norm_x[k] * densities_g_cm3[k] for k in norm_x}


def accept_revision(
    initial_statuses: Mapping[str, str],
    revised_statuses: Mapping[str, str],
) -> bool:
    """Equation (8): Non-regression acceptance rule for single-round revision.

    Statuses must belong to {'PASS', 'FAIL', 'UNKNOWN'}.
    """
    valid = {"PASS", "FAIL", "UNKNOWN"}
    keys = set(initial_statuses.keys())
    if keys != set(revised_statuses.keys()):
        raise ValueError("Initial and revised status dictionaries must share identical keys.")

    for k in keys:
        if initial_statuses[k] not in valid or revised_statuses[k] not in valid:
            raise ValueError(f"Invalid status for dimension '{k}'.")

    fixed_at_least_one_fail = any(
        initial_statuses[k] == "FAIL" and revised_statuses[k] == "PASS" for k in keys
    )
    preserved_all_passes = all(
        revised_statuses[k] == "PASS"
        for k in keys
        if initial_statuses[k] == "PASS"
    )
    no_new_failures = all(
        revised_statuses[k] != "FAIL"
        for k in keys
        if initial_statuses[k] != "FAIL"
    )
    return fixed_at_least_one_fail and preserved_all_passes and no_new_failures
