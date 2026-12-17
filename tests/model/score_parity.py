#!/usr/bin/env python3
"""Score tally parity helper for tests/model/score.mjs.

stdin: {"cases": [{"name", "match": "<data folder>", "layers": [override layers]}]}
stdout: per case the rallies' score_before and prov.score_before after the override layers,
normalise and pipeline/score.py rescore (the same steps web/js/model.js buildModel does).
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "pipeline"))
import model as M  # noqa: E402
import score as S  # noqa: E402


def main():
    cases = json.load(sys.stdin)["cases"]
    raws = {}
    out = []
    for case in cases:
        if case["match"] not in raws:
            raws[case["match"]] = M.load_match_dict(os.path.join(ROOT, "data", case["match"], "match.json"),
                                                    overrides=False, tracks=False, derive=False)
        m = raws[case["match"]]
        snap = S.pipeline_snapshot(m)
        for layer in case["layers"]:
            m = M.apply_overrides(m, layer, [])
        m = M.normalise(M.apply_overrides(m, None))
        res = S.rescore(m, snap)
        out.append({"name": case["name"], "rescored": res is not None,
                    "sets": res["sets"] if res else None,
                    "rallies": [{"id": r["id"], "score_before": r.get("score_before"),
                                 "prov": (r.get("prov") or {}).get("score_before")} for r in m["rallies"]]})
    json.dump(out, sys.stdout)


if __name__ == "__main__":
    main()
