"""Court geometry and ball physics constants shared by the ball modules (court metres, seconds).

The canonical court model (with the net's sag from post to centre) is `model.COURT`, kept in
parity with web/js/config.js. The values here are the ones the ball tracker was tuned with; some
deliberately approximate the canonical model (see NET_H_FLAT).
"""
from __future__ import annotations

import numpy as np

G = np.array([0.0, 0.0, -9.81])          # gravity (m/s^2)
# quadratic drag constant k = 0.5 * rho * Cd * A / m  (padel ball: 57 g, 6.5 cm, Cd ~ 0.55); c = k |v|
K_DRAG = 0.5 * 1.2 * 0.55 * (np.pi * 0.0325 ** 2) / 0.057      # ~0.019 1/m
HW, HL = 5.0, 10.0                       # half width (x), half length (y): side walls, back glass
# The flight fitter's net: one flat tape height. model.COURT has 0.88 m at the centre and 0.92 m at
# the posts; this flat value is the fitter's approximation, not a copy of either.
NET_H_FLAT = 0.90
SERVICE_LINE = 6.95                      # |y| of the service lines (= model.COURT service line)
