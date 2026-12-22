"""Per-match facts of the ball stage, from match_config `ball` (no code defaults: each camera has its
own overlays, and holdout rally ids only mean something for the match they were picked on).

  burned_in_masks(match)       overlays burnt into the camera feed (broadcaster logos), where the
                               candidate search and the label proposals never look
                               (`ball.burned_in_masks`: boxes (x0, y0, x1, y1) as fractions of the
                               frame width and height; box edges are int(fraction * size), see
                               ball_camera.apply_masks)
  verifier_holdout(match)      rally ids the ball verifier never trains or validates on
                               (`ball.verifier_holdout_rallies`)

Unset: no masks, no holdout. Until 2026-12-22 court7's values were code defaults applied to every
match; they now live in court7's match_config (docs/BALL.md). The candidate caches are keyed by
window only, so a changed mask applies to windows detected after the change.
"""
from __future__ import annotations

import config


def _setting(match: str, key: str) -> list:
    return (config.load(match).get("ball") or {}).get(key) or []


def burned_in_masks(match: str) -> tuple[tuple[float, float, float, float], ...]:
    """match_config `ball.burned_in_masks`, else none."""
    return tuple(tuple(b) for b in _setting(match, "burned_in_masks"))


def verifier_holdout(match: str) -> tuple[str, ...]:
    """match_config `ball.verifier_holdout_rallies`, else none."""
    return tuple(_setting(match, "verifier_holdout_rallies"))
