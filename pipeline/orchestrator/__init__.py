"""The orchestrator behind pipeline/run.py (its CLI), one module per responsibility:

  common       the stages' Python, repo-relative paths, glob expansion
  code_deps    a stage's code inputs, derived from its scripts' imports
  stage_table  stages(m): every stage's kind, inputs, outputs and commands
  staleness    a stage's state (missing / incomplete / stale / fresh)
  local_stages the stages run in-process (proxies, calibration)
  astra_cost   the Astra cost estimate and the paid-call confirmation
  execute      `all` and the legacy runner: which stages run, in order
  new_match    `run.py new`
  report       `run.py status` (text and --json for GET /api/status)

Standard library only (run.py runs in any python3).
"""
