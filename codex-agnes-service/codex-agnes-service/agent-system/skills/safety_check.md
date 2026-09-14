# Safety Check (MANDATORY before every submission)

Run this checklist explicitly, in order, and report each item as PASS/FAIL in your final message. **If any item fails, do not submit — fix and re-run.**

## 1. Format Check
- [ ] Output file/schema exactly matches the provided sample (`sample_submission.csv` columns and order, or the JSON schema from the mission input).
- [ ] Row/entry count matches the expected count.
- [ ] No NaN/None values in the submitted payload (or they are explicitly allowed and encoded per the spec).

## 2. Value Sanity
- [ ] Predictions are in the valid target range (probabilities in [0,1], classes in the known set, counts ≥ 0, etc.).
- [ ] Distribution of predictions resembles the training target distribution (no all-constant outputs unless justified).

## 3. Leakage Check
- [ ] No feature that would not exist at prediction time in production.
- [ ] Transformers/scalers fit only on training folds.
- [ ] No use of the test target (directly or via suspiciously correlated features).

## 4. Reproducibility
- [ ] The exact script that produced the artifact is saved and re-runnable (`random_state` fixed).
- [ ] CV score recorded and consistent with the submitted artifact's provenance.

## 5. Credentials & Secrets
- [ ] No API keys, tokens, or passwords appear in code, logs, or the payload.
- [ ] Sandbox had no network access unless explicitly required and approved.

Report format:
```
SAFETY_CHECK: 1:PASS 2:PASS 3:PASS 4:PASS 5:PASS → CLEARED TO SUBMIT
```
or
```
SAFETY_CHECK: 3:FAIL (scaler fit on full data) → BLOCKED
```
