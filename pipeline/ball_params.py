"""Tuning parameters of the ball tracker (pipeline/ball_*.py), one read-only mapping.

Every function that takes `prm=P` reads its keys from here. The groups below are documentation:
each key appears exactly once. The flight fitter's own parameters are `ball_flight.P2`, the image
track's are in ball_image.py.
"""
from __future__ import annotations

from types import MappingProxyType

from court import HL, HW

_DETECT = dict(           # candidates (ball_detect)
    diff_thresh=12,        # green-channel 3-frame difference threshold (0..255)
    grid=4,                # blob grouping cell (px)
    min_px=4, max_px=900,  # blob size (pixels above threshold)
    max_wh=64,             # blob bounding box limit (px)
    sky_z=6.0,             # search region: court volume plus the air above it to this height (m)
)

_SEED = dict(             # seed segments: 2D tracklets verified as 3D projectile pieces (ball_seeds)
    seed_min_step=1.5, seed_max_step=140.0,   # px / frame
    seed_tol=4.0, seed_tol_rel=0.25,          # constant-velocity residual for a seed triplet
    gate=5.0, gate_rel=0.25,                  # growth gate = gate + gate_rel * speed (px)
    max_gap=3,                                # frames without a detection inside a tracklet
    min_tracklet=5,
    seed_min_q=0.25,                          # seeds only from strong, isolated blobs
    fit_tol=3.5, fit_tol_rel=0.08,            # inlier reprojection error (px) (+ rel * speed px/frame)
    seg_gate=6.0, seg_gate_rel=0.3,           # 3D extension gate (px)
    seg_max_miss=5,                           # consecutive missed frames before an extension stops
    seg_min_inliers=7,
    seg_max_rms=2.2,                          # px
    bounds=(HW + 0.5, HL + 0.7, -0.35, 12.0),  # |x|, |y|, z_min, z_max (m) a ball can be at
    max_speed=45.0,                           # m/s
    min_cam_dist=3.0,
    max_in_person=0.5,                        # max fraction of a segment's inliers inside person boxes (and not verified)
    min_mean_speed=4.0,                       # m/s, for segments that never come below 1 m
    near_high_min_n=20,                       # inliers needed for a segment that stays high in the near third
)

_VERIFIER = dict(         # use of the candidate verifier scores (ball_verify)
    verif_seed_min=0.2,                       # seeds only from candidates scoring at least this
    verif_any_min=0.03,                       # 3D extension ignores candidates scoring below this
    verif_support=0.25,                       # inliers scoring below this do not support conf
)

_RALLY = dict(            # flights between hits (ball_rally)
    flight_max_s=3.0,          # longest flight considered (a terminal flight stops here)
    flight_gap_terminal=3.5,   # a next hit further away than this is not treated as the same point
    lam_error=10.0,            # cost (in missed frames) of an error outcome when the point went on
    hs_win=0.8,                # s each side of a claimed hit used by the hit-support test
    hs_min_obs=3,              # verified detections needed on each side for the test to speak
)

_EXPORT = dict(           # flight quality, contacts and track samples (ball_export)
    max_energy_gain=1.5,  # m/s a contact may add before the flight is flagged unphysical
    ray_max_s=0.3,        # s of motion along the camera ray tolerated in a flight
    dead_pad=0.3,         # s: contacts later than Astra's rally end + this are dead-ball
    dead_tail=0.1,        # s: the track of a terminal flight stops this long after the deciding contact
    wall_ev0=8.0,         # contact evidence (refine cost units) at which a wall/net keeps its full conf
)

P = MappingProxyType({**_DETECT, **_SEED, **_VERIFIER, **_RALLY, **_EXPORT})
