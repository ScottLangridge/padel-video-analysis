"""The calibrated camera for the ball tracker (vectorised) and the candidate search region."""
from __future__ import annotations

import cv2
import numpy as np

import model  # canonical geometry
from ball_config import BURNED_IN_MASKS
from court import HL, HW

DEFAULT_IMAGE_SIZE = (1920, 1080)   # source px, when the calibration does not record image_size


class Camera:
    """Vectorised view of the canonical camera in pipeline/model.py (calibration.camera pose,
    calibration.distortion lens). The lens maths is model.py's (distort_normalised /
    undistort_normalised / rodrigues), so the ball tracker agrees with every other consumer; this
    class only batches it over numpy arrays and exposes R, t for the linear trajectory fit.

    Fitting works on undistorted *normalised* image coordinates (x_n = X_c / Z_c), where projection
    is a linear constraint on the 3D point."""

    def __init__(self, cal: dict):
        lens, cam = cal["distortion"], cal["camera"]
        self.K = np.array(lens["K"], float)
        self.dist = list(lens["dist"])
        self.fold = lens.get("fold_radius") or model.lens_fold_radius(self.dist)
        self.R = np.array(model.rodrigues(cam["rvec"]), float)
        self.tvec = np.array(cam["tvec"], float)
        self.C = -self.R.T @ self.tvec          # camera centre (court metres)
        self.f = float(self.K[0, 0])
        self.size = tuple(cal.get("image_size", DEFAULT_IMAGE_SIZE))

    def normalise(self, uv) -> np.ndarray:
        """Raw px (N x 2) -> undistorted normalised coordinates."""
        uv = np.asarray(uv, np.float64).reshape(-1, 2)
        xd = (uv[:, 0] - self.K[0, 2]) / self.K[0, 0]
        yd = (uv[:, 1] - self.K[1, 2]) / self.K[1, 1]
        x, y = model.undistort_normalised(xd, yd, self.dist, self.fold)
        return np.c_[x, y]

    def project_norm(self, X) -> np.ndarray:
        Xc = np.asarray(X, float).reshape(-1, 3) @ self.R.T + self.tvec
        return Xc[:, :2] / Xc[:, 2:3]

    def project(self, X) -> np.ndarray:
        """Court metres (N x 3) -> raw px (= model.px_from_court3d, batched)."""
        n = self.project_norm(X)
        x, y = model.distort_normalised(n[:, 0], n[:, 1], self.dist, self.fold)
        return np.c_[x * self.K[0, 0] + self.K[0, 2], y * self.K[1, 1] + self.K[1, 2]]

    def depth(self, X) -> np.ndarray:
        return (np.asarray(X, float).reshape(-1, 3) @ self.R.T + self.tvec)[:, 2]

    def ground(self, uv, z=0.0) -> np.ndarray:
        """Raw px -> court point on the plane at height z (= model.court_from_px_at_height)."""
        n = self.normalise(uv)
        rays = np.c_[n, np.ones(len(n))] @ self.R            # R^T [x, y, 1] per row
        s = (z - self.C[2]) / rays[:, 2]
        return self.C + s[:, None] * rays


def apply_masks(m: np.ndarray, masks, value=0) -> np.ndarray:
    """Set the boxes `masks` [(x0, y0, x1, y1) as fractions of the width / height] of image m to
    value (in place). Box edges are int(fraction * size), as the masks were tuned."""
    h, w = m.shape[:2]
    for x0, y0, x1, y1 in masks:
        m[int(h * y0): int(h * y1), int(w * x0): int(w * x1)] = value
    return m


def search_region(cal: dict, cam: Camera, sky_z: float, masks=BURNED_IN_MASKS) -> np.ndarray:
    """uint8 mask (source px): court volume mask plus the air above the court up to sky_z metres,
    minus the overlays burnt into the video (`masks`: ball_config.burned_in_masks)."""
    w, h = cam.size
    vol = np.array(cal["ext"]["court_volume_mask_px"], float)
    air = np.array([(sx * (HW + 0.3), y, sky_z) for sx in (-1, 1) for y in np.linspace(-6, HL + 0.3, 9)])
    pts = np.r_[vol, cam.project(air)]
    hull = cv2.convexHull(pts.astype(np.float32))[:, 0]
    m = np.zeros((h, w), np.uint8)
    cv2.fillPoly(m, [np.round(hull).astype(np.int32)], 255)
    return apply_masks(m, masks)
