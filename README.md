# TIMAgent

**TIMAgent: A Knowledge Graph- and Physics-Equation-Augmented AI Agent for Materials Design and Processing**

This repository provides the public benchmark parameters, tool applicability matrix, and standalone reference implementations of the classical physical equations and verification acceptance rules used in **TIMAgent** for silicone-based thermal interface material (TIM) process design.

## Overview

TIMAgent integrates structured domain knowledge retrieval, collaborative plan generation and review, staged physics-equation calculations, and independent verification-guided single-round revision across three silicone-based TIM classes:

- **Non-curing thermal greases** (`UG-01` – `UG-08`)
- **Two-part addition-cure thermally conductive silicones** (`US-01` – `US-08`)
- **Cured thermal pads** (`UP-01` – `UP-08`)

> **Note on Scope:** This public release contains non-core reference utilities (classical physical equations, revision acceptance logic, and public benchmark task parameters) for reproducibility and inspection. Full multi-agent orchestration pipelines, private prompts, and patent knowledge-graph databases are not included in this repository and may be requested from the corresponding author upon reasonable academic request.

## Repository Structure

```text
TIMAgent/
├── README.md
├── LICENSE
├── .gitignore
├── benchmark/
│   ├── public_parameters.json       # Machine-readable public parameters for the 24 TIM tasks
│   └── tool_coverage_matrix.csv     # Tool applicability matrix across the 24 tasks
├── src/
│   ├── __init__.py
│   ├── physics_equations.py         # Reference implementations of Eqs. (1)–(8)
│   └── verify_example.py            # Standalone runnable example using public parameters
└── tests/
    └── test_physics_equations.py    # Unit tests for equations and acceptance logic
```

## Implemented Reference Equations (`src/physics_equations.py`)

| Equation | Function | Description |
|---|---|---|
| Eq. (1) | `compute_composition_fractions` | Batch mass, component volume, volume fractions, and total filler volume fraction $\phi$ |
| Eq. (2) | `krieger_dougherty_viscosity` | Krieger–Dougherty relative viscosity $\eta_r$ |
| Eq. (3) | `max_filler_from_viscosity` | Maximum allowable filler volume fraction $\phi_{\mathrm{rheo}}$ under $\eta_{r,\max}$ |
| Eq. (4) | `feasible_filler_window` | Combined feasible filler loading window $[\phi_{\min}, \min(\phi_{\max}, \phi_{\mathrm{rheo}})]$ |
| Eq. (5) | `squeeze_flow_blt_um` | Isothermal Newtonian parallel-disk squeeze-flow bond-line thickness $h(t)$ |
| Eq. (6) | `bulk_thermal_resistance` | Area-normalized bulk thermal resistance $R''_{\mathrm{bulk}} = h / k$ |
| Eq. (7) | `solve_masses_from_volume_fractions` | Candidate weighing-table mass solver from normalized target volume fractions |
| Eq. (8) | `accept_revision` | Four-dimensional non-regression acceptance rule for single-round revision |

## Quick Start

Requires Python 3.9+ (standard library only, no external dependencies).

```bash
# Run the standalone benchmark example
python src/verify_example.py

# Run unit tests
python -m unittest discover -s tests -v
```

## License

This public release is distributed under the MIT License. See [LICENSE](LICENSE) for details.
