#!/usr/bin/env python3
"""Apply tests/model/cases.json with pipeline/model.py and print the results as JSON.
Used by tests/model/run.mjs, which does the same with web/js/model.js and compares."""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "pipeline"))
import model as M  # noqa: E402

KEYS = ("title", "teams", "players", "rallies", "shots", "events", "segments")


def main():
    base = M.load_match_dict(os.path.join(ROOT, "data", "synthetic", "match.json"), overrides=False,
                             tracks=False, derive=False)
    cases = json.load(open(os.path.join(ROOT, "tests", "model", "cases.json")))["cases"]
    out = []
    for case in cases:
        warnings = []
        m = base
        for layer in case["layers"]:
            m = M.apply_overrides(m, layer, warnings)
        m = M.normalise(M.apply_overrides(m, None))
        out.append({"name": case["name"], "warnings": warnings, **{k: m.get(k) for k in KEYS}})
    json.dump(out, sys.stdout)


if __name__ == "__main__":
    main()
