"""Ball tools: eye-check sheets, verifier training, the blind label set and the marker diagnosis
(docs/BALL.md, docs/BALL_BENCH.md). Run them as modules from the repo root:

  .venv/bin/python -m tools.ball.check --rallies r031        # eye-check sheets of tracked rallies
  .venv/bin/python -m tools.ball.verifier_train dataset|train|sheet
  .venv/bin/python -m tools.ball.labels sample|sheets|refine|zoom|merge|strips
  .venv/bin/python -m tools.ball.diag --labels data/<m>/labels/<file>.json

Each tool puts pipeline/ on sys.path itself (tools/pipeline_path.py) before its pipeline imports.
"""
