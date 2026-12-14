# Agent rules (team repo)

- Edit only this team's bot files (`general.py` and helpers next to it).
- Run the contract check: `python3 contract_smoke.py --bot .`
- No network, no subprocesses, no files outside this folder, no `/evaluate`.
- Allowed imports: Python stdlib, `arena`, `numpy`.
- `act(view)` must return in 150 ms. Invalid orders are dropped.
