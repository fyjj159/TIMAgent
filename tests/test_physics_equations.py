"""Unit tests for TIMAgent reference physics equations and acceptance logic."""

import unittest

from src.physics_equations import (
    accept_revision,
    bulk_thermal_resistance,
    compute_composition_fractions,
    feasible_filler_window,
    krieger_dougherty_viscosity,
    max_filler_from_viscosity,
    solve_masses_from_volume_fractions,
    squeeze_flow_blt_um,
)


class TestPhysicsEquations(unittest.TestCase):
    def test_composition_and_inverse_mass_roundtrip(self):
        rho = {"AlN": 3.26, "ZnO": 5.61, "base": 1.08}
        target_x = {"AlN": 0.25, "ZnO": 0.25, "base": 0.50}
        masses = solve_masses_from_volume_fractions(target_x, rho, batch_mass_g=270.0)
        res = compute_composition_fractions(masses, rho, ["AlN", "ZnO"])
        self.assertAlmostEqual(res["total_mass_g"], 270.0, places=6)
        self.assertAlmostEqual(res["filler_volume_fraction"], 0.50, places=6)

    def test_krieger_dougherty_and_inverse(self):
        phi_m, eta = 0.72, 2.5
        eta_r = krieger_dougherty_viscosity(0.50, phi_m, eta)
        self.assertAlmostEqual(eta_r, 8.45, places=2)
        phi_cap = max_filler_from_viscosity(eta_r, phi_m, eta)
        self.assertAlmostEqual(phi_cap, 0.50, places=6)

    def test_feasible_window_narrowing(self):
        lo, hi, ok = feasible_filler_window(0.46, 0.54, 9.0, 0.72, 2.5)
        self.assertTrue(ok)
        self.assertLess(hi, 0.54)

    def test_squeeze_flow_and_thermal_resistance(self):
        blt = squeeze_flow_blt_um(300.0, 47.0, 28.0, 85.0, 8.0)
        r_bulk = bulk_thermal_resistance(blt, 3.3)
        self.assertAlmostEqual(blt, 24.88, places=2)
        self.assertAlmostEqual(r_bulk, 7.54, places=2)

    def test_fixed_thickness_thermal_resistance(self):
        self.assertAlmostEqual(bulk_thermal_resistance(900.0, 3.7), 243.24, places=2)

    def test_acceptance_rule(self):
        s0 = {"H1": "FAIL", "H2": "FAIL", "H3": "PASS", "H4": "PASS"}
        self.assertTrue(accept_revision(s0, {"H1": "PASS", "H2": "PASS", "H3": "PASS", "H4": "PASS"}))
        self.assertFalse(accept_revision(s0, {"H1": "PASS", "H2": "PASS", "H3": "FAIL", "H4": "PASS"}))
        self.assertFalse(accept_revision(
            {"H1": "UNKNOWN", "H2": "PASS", "H3": "PASS", "H4": "PASS"},
            {"H1": "PASS", "H2": "PASS", "H3": "PASS", "H4": "PASS"},
        ))


if __name__ == "__main__":
    unittest.main()
