# TIMAgent

Code and public benchmark parameters for **TIMAgent: A Knowledge and Physics-Enhanced LLM Agent toward Materials Synthesis and Processing**.

## Repository Structure

```text
TIMAgent/
├── tim.py                        # CLI entry point (tim-llm-session-1.1.0)
├── requirements.txt              # Python package dependencies
├── research/edrp/design_agent/   # Core TIMAgent framework (Design/Review agents, 10 tools, KG & text retrieval, SQLite sessions)
├── physics_toolchain_v0/         # Physical constraint modules (Krieger–Dougherty viscosity, Stefan squeeze-flow BLT, bulk thermal resistance)
├── evaluation/                   # 24-task benchmark definitions, H1–H4 verifier, ablation runners, standardized audit & external PoLL scripts
├── plotting/                     # Scripts for reproducing manuscript quantitative figures (Figs. 2–9, Fig. S2, Fig. S5)
├── src/                          # Standalone physics equations and minimal verification script
├── benchmark/                    # Public parameters for the 24 TIM design tasks (no proprietary patent text)
└── tests/                        # Unit tests for the standalone physical equations
```

## Quick Start (Offline Verification)

The standalone physical models and public 24-task benchmark parameters run with standard Python 3.9+ and require no external API keys or database setup:

```bash
python -m unittest discover -s tests -v
python src/verify_example.py
```

## Full Agent & Evaluation Scripts

- **Agent runtime**: `tim.py` and `research/edrp/design_agent/` implement the collaborative Design/Review agent workflow, Neo4j embodiment-level graph queries, source-passage retrieval, and SQLite session versioning. Running live sessions requires a local Neo4j instance and LLM API credentials configured via environment variables (`NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD`, and provider API keys).
- **Benchmark & plotting**: `evaluation/` contains the 24-task benchmark definitions (`bank.py`), closed-loop revision orchestrator (`orchestrator_v3.py`, `reviewed_v3.py`), four-constraint deterministic checker (`evaluator_v3.py`), ablation scripts, and external multi-model evaluation scripts. `plotting/` contains the Python scripts used to generate the manuscript figures from aggregated evaluation outputs.

## Data Note

Raw patent documents, local Neo4j database dumps, and full raw LLM response logs are omitted from this repository. Public task specifications and tool coverage metadata are provided under `benchmark/`.

## License

MIT License. See [LICENSE](LICENSE) for details.
