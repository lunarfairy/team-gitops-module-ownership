# Team GitOps Projects with Module Ownership

Executable attribution testbed, public Terraform repository mining pipeline, and Monte Carlo assessment and trial-design simulations for evaluating individual contribution attribution in team GitOps cloud computing projects.

## Repository Layout

- `testbed/` — Study 1 executable GitOps attribution testbed (`testbed/`), reference four-module course repository (`template_repo/`), git-porcelain validation (`validation/porcelain_validation.json`), and aggregated scenario metrics (`results/`).
- `study2_mining/` — Study 2 mining and analysis scripts (`*.py`), stratified GitHub query specification (`candidates_queries.json`), pinned repository commit list (`repo_list_head_shas.csv`), tidy datasets (`data/`), and course-length window and calibration outputs (`out/`).
- `study3_simulations/` — Study 3 estimator, viva, and cluster-randomised trial simulations (`code/`), Study 1/2 calibration inputs (`inputs/`), simulation outputs (`results/`), and main-text figure builder (`make_figures.py`).

## Requirements

- Python 3.11+ (`pip install -r requirements.txt`)
- `git` on `PATH` (for Study 1 testbed history generation and Study 2 repository mining)

## Reproduction Entry Points

1. **Regenerate main-text figures and PPV table** (from precomputed Study 1–3 outputs):
   ```bash
   cd study3_simulations
   python make_figures.py
   ```
   Writes `study3_simulations/figures/*.pdf|png` (Figures 1–5) and `study3_simulations/results/ppv_table.csv` (Table 6).

2. **Study 1 (Executable GitOps testbed)**:
   ```bash
   cd testbed
   python -m testbed.run --part 0 --nparts 18 --semesters 200 --out results/parts
   python -m testbed.aggregate_v2 --root results
   python -m testbed.error_kernels --root results
   python -m testbed.validate --out validation --sids 0,1
   ```

3. **Study 2 (Public Terraform repository analysis)**:
   ```bash
   cd study2_mining
   python revision_analysis.py --data data --out out
   ```
   Optional full re-cloning at pinned commit SHAs: `python reproduce.py --list repo_list_head_shas.csv --included-only --strata integrated --threads 16 --workdir work`.

4. **Study 3 (Monte Carlo assessment & trial-design simulations)**:
   ```bash
   cd study3_simulations
   python code/sim_marks_v4.py code/cfg_marks_final.json results/marks_final_v4
   python code/sim_design_v2.py code/design_v2_cells.json results/design_v2_results.csv
   python code/sim_power.py
   ```

## Display Item Mapping

| Manuscript Item | Generating Script | Primary Output File |
|---|---|---|
| Table 3 | `testbed/testbed/aggregate_v2.py` | `testbed/results/results_threat_outcomes_v2.csv` |
| Fig. 1, Fig. 2 | `study3_simulations/make_figures.py` | `study3_simulations/inputs/results_v2_all_cells_recomputed.csv` |
| Table 4, Fig. 3 | `study2_mining/revision_analysis.py` | `study2_mining/out/revision_numbers.json` |
| Table 5, Fig. 4, Table 6 | `study3_simulations/code/sim_marks_v4.py`, `make_figures.py` | `study3_simulations/results/marks_final_v4.csv`, `ppv_table.csv` |
| Fig. 5 | `study3_simulations/code/sim_design_v2.py`, `make_figures.py` | `study3_simulations/results/design_v2_results.csv`, `historical_cohort_typeI.csv` |

## Data Sources and License

Study 1 and Study 3 are computational; no student or human-participant data were collected. Study 2 mines public GitHub Terraform repositories indexed by commit SHA in `study2_mining/repo_list_head_shas.csv`. Released under the MIT License (`LICENSE`).
