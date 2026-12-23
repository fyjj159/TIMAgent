# TIMAgent

Code and benchmark data accompanying the manuscript:

**TIMAgent: A Knowledge Graph- and Physics-Equation-Augmented AI Agent for Materials Design and Processing**

## Contents

- `src/physics_equations.py`: Implementations of the composition, rheological (Krieger–Dougherty), squeeze-flow, bulk thermal resistance, and revision acceptance equations described in Sections 2.3 and 2.4.
- `src/verify_example.py`: Example script for running pre-generation screening and composition checks on representative tasks.
- `benchmark/public_parameters.json`: Input parameters for the 24 silicone-based thermal interface material (TIM) design tasks (non-curing thermal greases, two-part thermally conductive silicones, and cured thermal pads).
- `benchmark/tool_coverage_matrix.csv`: Tool applicability across the 24 tasks.
- `tests/test_physics_equations.py`: Unit tests for the physical equations and revision acceptance criteria.

## Usage

Python 3.9 or later (standard library only).

```bash
python src/verify_example.py
python -m unittest discover -s tests
```

## Availability

Additional source code and evaluation records are available from the corresponding author upon reasonable request.

## License

MIT License. See `LICENSE` for details.
