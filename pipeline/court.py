"""Court geometry and ball physics constants shared by the ball modules (court metres, seconds).

The canonical court model (with the net's sag from post to centre) is `schema.COURT`, kept in
parity with web/js/config.js; the dimensions here are read from it, never copied.
"""
from __future__ import annotations

import numpy as np

from schema import COURT

G = np.array([0.0, 0.0, -9.81])          # gravity (m/s^2)
# quadratic drag constant k = 0.5 * rho * Cd * A / m  (padel ball: 57 g, 6.5 cm, Cd ~ 0.55); c = k |v|
K_DRAG = 0.5 * 1.2 * 0.55 * (np.pi * 0.0325 ** 2) / 0.057      # ~0.019 1/m
HW, HL = COURT["half_width"], COURT["half_length"]     # 5 m, 10 m: side walls (x), back glass (y)
SERVICE_LINE = COURT["service_line"]     # 6.95 m: |y| of the service lines
NET_H_CENTRE, NET_H_POST = COURT["net_height_centre"], COURT["net_height_post"]   # 0.88 m, 0.92 m


def net_tape_height(x):
    """Height (m) of the top of the net tape at court x (scalar or array): NET_H_CENTRE at the centre,
    rising to NET_H_POST at the posts (|x| = HW) as a parabola in x / HW, post height beyond them.

    Why a parabola: a tensioned cable under its own weight sags as a catenary, which is a parabola
    to well under a millimetre at this sag (4 cm over 5 m), and it is the tape shape calibrate.py
    fits the camera to (calibrate.py uses this function), so the 3D camera and the fitter agree on where
    the tape is. Every caller has the ball's x, so no single "net height" is ever needed."""
    u = np.minimum(np.abs(x) / HW, 1.0)
    return NET_H_CENTRE + (NET_H_POST - NET_H_CENTRE) * u * u
