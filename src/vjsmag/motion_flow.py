"""OpenCV image motion with bounded feature trajectories and validity checks."""

from dataclasses import dataclass
import importlib
from math import atan2, degrees, hypot
from typing import Any

MAX_TRACKS = 72
MAX_ACTIVE = 64
_GRID = 4


@dataclass(frozen=True)
class TrackPoint:
    frame: int
    x: float
    y: float


@dataclass(frozen=True)
class Flow:
    points: dict[int, tuple[float, float]]
    flow_p50_px_s: float | None
    intensity_p90_px_s: float | None
    active_fraction: float | None
    dominant_direction: str | None
    direction_agreement: float | None
    translation_dx: float | None
    translation_dy: float | None
    translation_support: float | None
    occupied_tiles: int
    residual_p75_px: float | None
    scale_ratio: float | None
    rotation_degrees: float | None
    similarity_support: float | None
    similarity_residual_p85_px: float | None


class OpenCVUnavailable(ValueError):
    pass


class OpenCV:
    def __init__(self) -> None:
        try:
            self.cv = importlib.import_module("cv2")
            self.np = importlib.import_module("numpy")
        except (ImportError, OSError):
            raise OpenCVUnavailable("approved_opencv_runtime_unavailable") from None
        self.cv.setNumThreads(1)
        self.cv.ocl.setUseOpenCL(False)
        self.cv.setRNGSeed(112)
        self.versions = {"opencv": self.cv.__version__, "numpy": self.np.__version__}

    def image(self, data: bytes, width: int, height: int) -> Any:
        return self.np.frombuffer(data, dtype=self.np.uint8).reshape((height, width))

    def features(self, image: Any, nearby: tuple[tuple[float, float], ...], limit: int) -> tuple[tuple[float, float], ...]:
        if limit <= 0:
            return ()
        mask = self.np.full(image.shape, 255, dtype=self.np.uint8)
        for x, y in nearby:
            self.cv.circle(mask, (round(x), round(y)), 5, 0, -1)
        points = self.cv.goodFeaturesToTrack(image, maxCorners=limit, qualityLevel=.015,
                                          minDistance=5, blockSize=5, mask=mask)
        if points is None:
            return ()
        return tuple((float(x), float(y)) for x, y in points.reshape(-1, 2))

    def _lk(self, a: Any, b: Any, points: dict[int, tuple[float, float]]) -> dict[int, tuple[float, float]]:
        if not points:
            return {}
        cv, np = self.cv, self.np
        p0 = np.asarray(list(points.values()), dtype=np.float32).reshape(-1, 1, 2)
        criteria = (cv.TERM_CRITERIA_EPS | cv.TERM_CRITERIA_COUNT, 25, .02)
        p1, forward, err = cv.calcOpticalFlowPyrLK(a, b, p0, None, winSize=(19, 19), maxLevel=2, criteria=criteria)
        if p1 is None or forward is None or err is None:
            return {}
        finite = np.isfinite(p1).reshape(-1, 2).all(axis=1)
        p1[~finite] = 0
        reverse, back, _ = cv.calcOpticalFlowPyrLK(b, a, p1, None, winSize=(19, 19), maxLevel=2, criteria=criteria)
        if reverse is None or back is None:
            return {}
        discrepancy = np.linalg.norm((reverse - p0).reshape(-1, 2), axis=1)
        offsets = np.linalg.norm((p1 - p0).reshape(-1, 2), axis=1)
        valid = (finite & (forward.ravel() > 0) & (back.ravel() > 0)
                 & (err.ravel() < 22) & (discrepancy <= .85) & (offsets <= .30 * min(a.shape)))
        height, width = a.shape
        return {key: (float(x), float(y))
                for key, keep, (x, y) in zip(points, valid, p1.reshape(-1, 2), strict=True)
                if keep and 2 <= x < width - 2 and 2 <= y < height - 2}

    def _similarity(self, shape: tuple[int, int], initial: dict[int, tuple[float, float]],
                    tracked: dict[int, tuple[float, float]]) -> tuple[float | None, float | None, float | None, float | None]:
        if len(tracked) < 12:
            return None, None, None, None
        before = self.np.asarray([initial[key] for key in tracked], dtype=self.np.float32)
        after = self.np.asarray(list(tracked.values()), dtype=self.np.float32)
        matrix, mask = self.cv.estimateAffinePartial2D(
            before, after, method=self.cv.RANSAC, ransacReprojThreshold=1.0, maxIters=150, confidence=.99, refineIters=5,
        )
        if matrix is None or mask is None or not self.np.isfinite(matrix).all():
            return None, None, None, None
        errors = self.np.linalg.norm(after - (before @ matrix[:, :2].T + matrix[:, 2]), axis=1)
        p85 = float(self.np.percentile(errors, 85))
        inliers = mask.ravel().astype(bool)
        support = float(self.np.mean(inliers))
        height, width = shape
        occupied = len({(min(_GRID - 1, int(x * _GRID / width)), min(_GRID - 1, int(y * _GRID / height)))
                        for (x, y), keep in zip(after, inliers, strict=True) if keep})
        if int(self.np.sum(inliers)) < 10 or support < .75 or occupied < 8 or p85 > .56:
            return None, None, support, p85
        a, b = float(matrix[0, 0]), float(matrix[1, 0])
        return hypot(a, b), degrees(atan2(b, a)), support, p85

    def flow(self, a: Any, b: Any, points: dict[int, tuple[float, float]], dt: float) -> Flow:
        cv, np = self.cv, self.np
        tracked = self._lk(a, b, points)
        dense = cv.calcOpticalFlowFarneback(a, b, None, .5, 3, 17, 3, 5, 1.2, 0)
        # Texture mask limits claims from aperture-free, flat regions.
        texture = cv.cornerMinEigenVal(a, blockSize=5)
        mask = cv.dilate((texture > .0002).astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
        dense_vectors = dense[mask & np.isfinite(dense).all(axis=2)]
        p50: float | None = None
        p90: float | None = None
        active: float | None = None
        agreement: float | None = None
        direction: str | None = None
        if len(dense_vectors) >= 24:
            magnitude = np.linalg.norm(dense_vectors, axis=1)
            p50, p90 = (float(value) / dt for value in np.percentile(magnitude, (50, 90)))
            is_active = magnitude >= .35
            active = float(np.mean(is_active))
            directions = dense_vectors[is_active]
            if len(directions) >= 12:
                vx, vy = np.mean(directions / np.linalg.norm(directions, axis=1, keepdims=True), axis=0)
                agreement = min(1., hypot(float(vx), float(vy)))
                direction = screen_direction(float(vx), float(vy)) if agreement >= .45 else None
        dx = dy = support = residual = None
        occupied = 0
        if len(tracked) >= 6:
            vectors = np.asarray([(x - points[key][0], y - points[key][1]) for key, (x, y) in tracked.items()])
            center = np.median(vectors, axis=0)
            errors = np.linalg.norm(vectors - center, axis=1)
            residual = float(np.percentile(errors, 75))
            inliers = errors <= 1.25
            support = float(np.mean(inliers))
            height, width = a.shape
            occupied = len({(min(_GRID - 1, int(x * _GRID / width)), min(_GRID - 1, int(y * _GRID / height)))
                            for (x, y), keep in zip(tracked.values(), inliers, strict=True) if keep})
            if int(np.sum(inliers)) >= 8 and support >= .65 and occupied >= 6:
                dx, dy = (float(value) for value in np.median(vectors[inliers], axis=0))
        scale, rotation, similarity, p85 = self._similarity(a.shape, points, tracked)
        return Flow(tracked, p50, p90, active, direction, agreement, dx, dy, support, occupied, residual,
                    scale, rotation, similarity, p85)


def screen_direction(x: float, y: float) -> str:
    directions = ("right", "down_right", "down", "down_left", "left", "up_left", "up", "up_right")
    return directions[round(degrees(atan2(y, x)) / 45) % 8]
