# Python Coding Standards

All code produced by any agent in this team MUST follow these rules.

## Style
- PEP 8, max line length 100. Use `black`-compatible formatting.
- Type hints on every function signature.
- Docstrings (Google style) on every public function and module.

## Data Science Conventions
- Always set `random_state=42` where a seed is accepted.
- Use `pathlib.Path`, never string path concatenation.
- Config constants at the top of the file or in a `CONFIG` dict — no magic numbers inline.
- Every script must be runnable end-to-end with `python script.py` and log progress with `logging` (not `print`) except final result summaries.

## ML Rules
- Separate: data loading → feature engineering → model → evaluation → prediction. One function each.
- CV splits created once and reused across all model comparisons.
- Never fit transformers on the full dataset — fit on train folds only (prevent leakage).
- Metrics: always report mean ± std across folds.

## Error Handling
- Validate inputs at function entry (`ValueError` with a helpful message).
- Wrap I/O in try/except with actionable error messages; never swallow exceptions silently.
- Use `with open(...)` / context managers for all file and network handles.
