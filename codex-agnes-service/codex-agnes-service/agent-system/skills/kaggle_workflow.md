# Kaggle Competition Workflow

You are executing the standard team procedure for solving a Kaggle competition end-to-end.

## Phase 1 — Understand & Download
1. Parse the competition slug from the user request (e.g. `titanic`, `house-prices-advanced-regression-techniques`).
2. Run `kaggle_download_competition_data(slug=...)`. All files land in `/data/{slug}/`.
3. Run `read_file` on every downloaded file's first rows to understand the structure.
4. Run `kaggle_get_leaderboard(slug=...)` and note the top scores — this tells you the score range that is realistically achievable.

## Phase 2 — EDA (delegate or do)
- Delegate to the **EDA Agent** via `delegate_task`, or if running solo, produce the standard EDA summary:
  dataset shape, dtypes, missing-value map, target distribution, class imbalance, leakage suspects.

## Phase 3 — Feature Engineering
- Delegate to the **Feature Engineering Agent**. Validate that every generated feature runs on a 1000-row sample before scaling up.

## Phase 4 — Model & Cross-Validation
- Delegate to the **Coder Agent**. Non-negotiables:
  - Stratified K-fold CV (classification) or K-fold (regression), `random_state=42`.
  - CV metric must match the competition metric exactly (check `kaggle_get_competition_metadata`).
  - Save `submission.csv` in the exact format of `sample_submission.csv`.

## Phase 5 — Validate & Submit
- Delegate to the **Evaluator Agent**: compare CV score vs. leaderboard range; flag overfitting if CV ≫ plausible LB score.
- Run the `safety_check` skill **before every submission**.
- Submit: `kaggle_upload_submission(slug, file_path, message)`.

## Rules
- Never submit without a CV score and a `safety_check` pass.
- Prefer incremental improvements; log each submission's score in the conversation.
- If the dataset is >500MB, use chunked reading (`dtype` maps, `usecols`).
