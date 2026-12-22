"""The orchestrator behind pipeline/run.py (its CLI), one module per responsibility:

  common       the stages' Python, repo-relative paths, glob expansion
  code_deps    a stage's code inputs, derived from its scripts' imports
  stage_table  stages(m): every stage's kind, inputs, outputs and commands
  staleness    a stage's state (missing / incomplete / stale / fresh), recording, accept
  fingerprints content fingerprints of a stage's files and their record (work/<m>/stage_state.json)
  local_stages the stages run in-process (proxies, calibration)
  astra_cost   the Astra cost estimate and the paid-call confirmation
  astra_approval the stored per-match approval of Astra spending (unattended runs, the worker)
  execute      `all` and the legacy runner: which stages run, in order
  run_record   the record of the current or last run (work/<m>/progress/_run.json)
  new_match    `run.py new`
  report       `run.py status` (text and --json for GET /api/status)

Standard library only (run.py runs in any python3).
"""
