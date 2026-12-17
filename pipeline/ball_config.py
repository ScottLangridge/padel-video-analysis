"""Per-match facts of the ball stage, each a code default that match_config `ball` may override.

  burned_in_masks(match)       overlays burnt into the camera feed (broadcaster logos), where the
                               candidate search and the label proposals never look
  verifier_holdout(match)      rally ids the ball verifier never trains or validates on

The defaults apply to every match (as they did when they lived in ball.py and ball_verify.py). A
match_config `ball.burned_in_masks` / `ball.verifier_holdout_rallies` replaces them for that match
(an empty list: none). The candidate caches are keyed by window only, so a changed mask applies
to windows detected after the change.
"""
from __future__ import annotations

import config

# The camera feed's burned-in overlays: boxes (x0, y0, x1, y1) as fractions of the frame width and
# height (bottom left, bottom right, top right). Box edges are int(fraction * size): see
# ball_camera.apply_masks.
BURNED_IN_MASKS = ((0, 0.86, 0.14, 1), (0.77, 0.925, 1, 1), (0.875, 0, 1, 0.085))

# The eye-check rallies of docs/BALL.md: never used for verifier training or validation.
VERIFIER_HOLDOUT_RALLIES = ("r018", "r019", "r027", "r028", "r031", "r075", "r123", "r162", "r165", "r191")


def _override(match: str, key: str):
    return (config.load(match).get("ball") or {}).get(key)


def burned_in_masks(match: str) -> tuple[tuple[float, float, float, float], ...]:
    """match_config `ball.burned_in_masks` when set, else BURNED_IN_MASKS."""
    v = _override(match, "burned_in_masks")
    return BURNED_IN_MASKS if v is None else tuple(tuple(b) for b in v)


def verifier_holdout(match: str) -> tuple[str, ...]:
    """match_config `ball.verifier_holdout_rallies` when set, else VERIFIER_HOLDOUT_RALLIES."""
    v = _override(match, "verifier_holdout_rallies")
    return VERIFIER_HOLDOUT_RALLIES if v is None else tuple(v)
