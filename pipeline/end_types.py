"""The end_type vocabulary of the Astra endings pass (prompts/endings_schema_v2.json enum, minus "let"
and "unclear"): the one list of end types in code. Standard library only (fuse imports it).

For each end type: does the last hitter's pair win the point (astra_endings' consistency check), and
which annotation end reason fuse's winner rule reads it as.
"""
from __future__ import annotations

#            end_type                            hitter's pair wins   end reason (fuse's winner rule)
END_TYPES = {"winner_bounce_in_then_unreturned": (True, "winner"),
             "double_bounce_missed": (True, "winner"),
             "out_before_bounce_back": (False, "out_back"),
             "out_side_left": (False, "out_left"),
             "out_side_right": (False, "out_right"),
             "net": (False, "net"),
             "double_fault": (False, "double_fault"),
             "forced_error": (False, "forced_error"),
             "unforced_error": (False, "unforced_error")}

HITTER_WINS = {k: wins for k, (wins, _) in END_TYPES.items()}
END_REASON = {k: reason for k, (_, reason) in END_TYPES.items()}
