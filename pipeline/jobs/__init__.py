"""The unattended worker behind pipeline/worker.py (its CLI): a file-based job queue that drives matches
through the orchestrator (pipeline/orchestrator/, via `run.py` subprocesses), one heavy job at a time.
docs/WORKER.md is the contract (requests, job states, status files) and the ops guide.

  contract   paths and vocabularies: request kinds, job states, phases, needs-you reasons
  requests   request files: submit (any client), validate, take in order (the worker)
  state      the per-match job record work/<m>/job.json (written by the worker only) and its transitions
  outcome    what a finished run.py phase means for the job (the state machine's decisions; pure)
  eta        per-stage rates from past runs on this machine (work/_queue/rates.json), stage % and ETA
  notify     phone push (Pushover, credentials from ~/.config/ntfy/ntfy.yml) on needs-you / done / failed
  astra_login  the free codex login check before Astra work
  runner     the long-running loop: requests, scheduling, run.py subprocesses, live status

Standard library only (the worker runs run.py, which runs the stages in $PYTHON).
"""
