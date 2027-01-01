"""Extract boxed components and conservatively trace connected orthogonal ink."""

from __future__ import annotations

from collections import deque
import importlib
from typing import Any

from .composition_types import Raster
from .diagram_types import Contact, MAX_EDGE, MAX_NODES, MAX_PIXELS, MAX_STROKES, Rect, Side, Stroke

_MARGIN = 3
_CONTACT = 7


class GeometryUnavailable(ValueError):
    pass


class Geometry:
    def __init__(self) -> None:
        try:
            self.cv = importlib.import_module("cv2")
            self.np = importlib.import_module("numpy")
        except (ImportError, OSError):
            raise GeometryUnavailable("approved_opencv_runtime_unavailable") from None
        self.cv.setNumThreads(1)
        self.cv.ocl.setUseOpenCL(False)

    def grayscale(self, raster: Raster) -> Any:
        if (min(raster.width, raster.height) < 64 or max(raster.width, raster.height) > MAX_EDGE
                or raster.width * raster.height > MAX_PIXELS):
            raise ValueError("diagram_raster_limit")
        rgb = self.np.frombuffer(raster.rgb, dtype=self.np.uint8).reshape((raster.height, raster.width, 3))
        return self.cv.cvtColor(rgb, self.cv.COLOR_RGB2GRAY)

    def ink(self, gray: Any) -> Any:
        # Restrict to dark ink on light paper; the normalized input retains original coordinates.
        _, pixels = self.cv.threshold(gray, 0, 1, self.cv.THRESH_BINARY_INV | self.cv.THRESH_OTSU)
        if float(pixels.mean()) > .35:
            raise ValueError("unsupported_dark_or_dense_diagram")
        return pixels

    def boxes(self, ink: Any) -> tuple[Rect, ...]:
        contours, _ = self.cv.findContours(ink, self.cv.RETR_LIST, self.cv.CHAIN_APPROX_SIMPLE)
        if len(contours) > 5000:
            raise ValueError("diagram_contour_limit")
        options = []
        height, width = ink.shape
        for contour in contours:
            x, y, w, h = self.cv.boundingRect(contour)
            if not (w >= 52 and h >= 28 and x >= 2 and y >= 2 and x + w <= width - 2 and y + h <= height - 2):
                continue
            if self.cv.contourArea(contour) < .93 * (w - 1) * (h - 1):
                continue
            corners = self.cv.approxPolyDP(contour, 2., True)
            if len(corners) != 4:
                continue
            options.append(Rect(x, y, x + w, y + h))
        retained: list[Rect] = []
        for candidate in sorted(options, key=lambda box: (-box.area, box)):
            if not any(self._duplicate(prior, candidate) for prior in retained):
                retained.append(candidate)
        if len(retained) > MAX_NODES:
            raise ValueError("diagram_node_limit")
        # Nested/overlapping symbols require a richer grammar. Do not select either by size.
        return tuple(sorted((box for box in retained if not any(
            other != box and other.overlaps(box) for other in retained)), key=lambda box: (box.y0, box.x0)))

    @staticmethod
    def _duplicate(a: Rect, b: Rect) -> bool:
        width = max(0, min(a.x1, b.x1) - max(a.x0, b.x0))
        height = max(0, min(a.y1, b.y1) - max(a.y0, b.y0))
        intersection = width * height
        return intersection >= .84 * (a.area + b.area - intersection)

    def ocr_page(self, gray: Any, boxes: tuple[Rect, ...]) -> bytes:
        # Retain exact raster positions; erase wires before OCR so they cannot become label tokens.
        canvas = self.np.full(gray.shape, 255, dtype=self.np.uint8)
        for rect in boxes:
            slice_ = (slice(rect.y0 + 4, rect.y1 - 4), slice(rect.x0 + 4, rect.x1 - 4))
            canvas[slice_] = gray[slice_]
        height, width = gray.shape
        return f"P5\n{width} {height}\n255\n".encode() + canvas.tobytes()

    def strokes(self, ink: Any, boxes: tuple[Rect, ...]) -> tuple[Stroke, ...]:
        if not boxes:
            return ()
        exterior = ink.copy()
        height, width = ink.shape
        for box in boxes:
            exterior[max(0, box.y0 - _MARGIN):min(height, box.y1 + _MARGIN),
                     max(0, box.x0 - _MARGIN):min(width, box.x1 + _MARGIN)] = 0
        count, labels, stats, _ = self.cv.connectedComponentsWithStats(exterior, connectivity=8)
        if count > 4000:
            raise ValueError("diagram_ink_limit")
        result: list[Stroke] = []
        for label in range(1, count):
            x, y, w, h, area = (int(value) for value in stats[label])
            if area < 13 or max(w, h) < 13:
                continue
            region = Rect(x, y, x + w, y + h)
            component = labels[y:y + h, x:x + w] == label
            contacts = self._contacts(component, region, boxes, ink)
            if not contacts and max(w, h) < 42:
                continue
            if len(result) >= MAX_STROKES:
                raise ValueError("diagram_stroke_limit")
            result.append(self._trace(f"stroke-{len(result) + 1}", region, component, contacts))
        return tuple(result)

    def _contacts(self, component: Any, region: Rect, boxes: tuple[Rect, ...], ink: Any) -> tuple[Contact, ...]:
        py, px = self.np.nonzero(component)
        px, py = px + region.x0, py + region.y0
        result = []
        for index, box in enumerate(boxes, 1):
            if (region.x1 + _CONTACT < box.x0 or region.x0 - _CONTACT > box.x1
                    or region.y1 + _CONTACT < box.y0 or region.y0 - _CONTACT > box.y1):
                continue
            inside_y = (py >= box.y0 + 6) & (py < box.y1 - 6)
            inside_x = (px >= box.x0 + 6) & (px < box.x1 - 6)
            for side, mask in (
                (Side.LEFT, inside_y & (px < box.x0) & (px >= box.x0 - _CONTACT)),
                (Side.RIGHT, inside_y & (px >= box.x1) & (px < box.x1 + _CONTACT)),
                (Side.TOP, inside_x & (py < box.y0) & (py >= box.y0 - _CONTACT)),
                (Side.BOTTOM, inside_x & (py >= box.y1) & (py < box.y1 + _CONTACT)),
            ):
                if not mask.any():
                    continue
                xs, ys = px[mask], py[mask]
                normal = xs if side in (Side.LEFT, Side.RIGHT) else ys
                tangent = ys if side in (Side.LEFT, Side.RIGHT) else xs
                # A continuous contact band is one terminal. Two separated bands are ambiguous.
                positions = sorted({int(p) for p in tangent})
                groups = [[positions[0]]]
                for pos in positions[1:]:
                    if pos - groups[-1][-1] > 2:
                        groups.append([])
                    groups[-1].append(pos)
                for group in groups:
                    keep = (tangent >= group[0]) & (tangent <= group[-1])
                    advance = normal[keep]
                    edge = max(advance) if side in (Side.LEFT, Side.TOP) else min(advance)
                    middle = round(float(self.np.median(tangent[keep])))
                    point = (int(edge), middle) if side in (Side.LEFT, Side.RIGHT) else (middle, int(edge))
                    # Check the ink hidden by border masking. Proximity alone does not establish a contact.
                    bridge = {
                        Side.LEFT: lambda x, y: ink[y, x:box.x0 + 1],
                        Side.RIGHT: lambda x, y: ink[y, box.x1 - 1:x + 1],
                        Side.TOP: lambda x, y: ink[y:box.y0 + 1, x],
                        Side.BOTTOM: lambda x, y: ink[box.y1 - 1:y + 1, x],
                    }[side]
                    if not any(bridge(int(x), int(y)).all() for x, y in zip(xs[keep], ys[keep], strict=True)):
                        continue
                    loc = Rect(int(xs[keep].min()), int(ys[keep].min()),
                               int(xs[keep].max()) + 1, int(ys[keep].max()) + 1)
                    result.append(Contact(f"node-{index}", side, point, loc))
        return tuple(result)

    def _arrow(self, component: Any, region: Rect, contact: Contact) -> Rect | None:
        cx, cy = contact.point
        outward = {Side.LEFT: (-1, 0), Side.RIGHT: (1, 0), Side.TOP: (0, -1), Side.BOTTOM: (0, 1)}[contact.side]
        dx, dy = outward
        slices = []
        for advance in range(21):
            section = []
            for side in range(-10, 11):
                x, y = cx + dx * advance - dy * side, cy + dy * advance + dx * side
                if (region.x0 <= x < region.x1 and region.y0 <= y < region.y1
                        and component[y - region.y0, x - region.x0]):
                    section.append((x, y, side))
            slices.append(section)
        widths = [len(section) for section in slices]
        peak = max(range(3, 14), key=lambda i: widths[i])
        if not (widths[peak] >= 8 and widths[0] <= widths[peak] - 3 and max(widths[15:]) <= 5
                and all(any(abs(side) <= 1 for _, _, side in section) for section in slices[:18])
                and min(side for _, _, side in slices[peak]) <= -3 and max(side for _, _, side in slices[peak]) >= 3):
            return None
        points = [point for section in slices[:15] for point in section]
        return Rect(min(x for x, _, _ in points), min(y for _, y, _ in points),
                    max(x for x, _, _ in points) + 1, max(y for _, y, _ in points) + 1)

    def _trace(self, id_: str, region: Rect, component: Any, contacts: tuple[Contact, ...]) -> Stroke:
        def unresolved(status: str) -> Stroke:
            return Stroke(id_, region, contacts, (), None, None, None, status)

        if len(contacts) > 2:
            return unresolved("ambiguous_branch_or_crossing")
        if len(contacts) != 2 or contacts[0].node == contacts[1].node:
            return unresolved("endpoint_unresolved")
        if any(max(c.region.x1 - c.region.x0, c.region.y1 - c.region.y0) > 13 for c in contacts):
            return unresolved("ambiguous_terminal_mark")
        arrows = [self._arrow(component, region, contact) for contact in contacts]
        if sum(arrow is not None for arrow in arrows) != 1:
            return unresolved("direction_unresolved")
        target = 0 if arrows[0] is not None else 1
        source, sink = contacts[1 - target], contacts[target]
        path = self._path(region, component, source, sink)
        if not path:
            return unresolved("ambiguous_or_untraceable_stroke")
        return Stroke(id_, region, contacts, path, source.node, sink.node, arrows[target], "visible_directed_candidate")

    def _path(self, region: Rect, component: Any, source: Contact, sink: Contact) -> tuple[tuple[int, int], ...]:
        np, cv = self.np, self.cv
        # The distance ridge gives a trace through the center, avoiding claims from the line width.
        distance = cv.distanceTransform(np.pad(component.astype(np.uint8), 1), cv.DIST_L2, 3)[1:-1, 1:-1]
        skeleton = _thin(np, component)
        points = {(int(x + region.x0), int(y + region.y0)) for y, x in zip(*np.nonzero(skeleton), strict=True)}
        if not points or len(points) > 10000:
            return ()
        directions = ((0, -1), (1, -1), (1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1))

        def nearby(point: tuple[int, int]) -> list[tuple[int, int]]:
            x, y = point
            return [(x + dx, y + dy) for dx, dy in directions]

        def dist(a: tuple[int, int], b: tuple[int, int]) -> int:
            return abs(a[0] - b[0]) + abs(a[1] - b[1])

        start = min(points, key=lambda point: (dist(point, source.point), point))
        end = min(points, key=lambda point: (dist(point, sink.point), point))
        if dist(start, source.point) > 6 or dist(end, sink.point) > 8:
            return ()
        for point in points:
            if min(dist(point, start), dist(point, end)) <= 19:
                continue
            adjacent = [p in points for p in nearby(point)]
            if sum(not a and b for a, b in zip(adjacent, adjacent[1:] + adjacent[:1])) >= 3:
                return ()
        pending = deque([start])
        parent: dict[tuple[int, int], tuple[int, int] | None] = {start: None}
        while pending:
            point = pending.popleft()
            if point == end:
                break
            for successor in nearby(point):
                if successor in points and successor not in parent:
                    parent[successor] = point
                    pending.append(successor)
        if end not in parent:
            return ()
        trace = []
        head: tuple[int, int] | None = end
        while head is not None:
            trace.append(head)
            head = parent[head]
        if any(distance[y - region.y0, x - region.x0] < .8 for x, y in trace):
            return ()
        simplify = cv.approxPolyDP(np.asarray(trace[::-1], dtype=np.int32).reshape(-1, 1, 2), 1.2, False)
        return tuple((int(x), int(y)) for x, y in simplify.reshape(-1, 2))


def _thin(np: Any, mask: Any) -> Any:
    """Zhang–Suen thinning on a padded bounded binary component."""
    data = np.pad(mask.astype(np.uint8), 1)
    center = data[1:-1, 1:-1]
    for _ in range(18):
        changed = False
        for stage in (0, 1):
            p = (data[:-2, 1:-1], data[:-2, 2:], data[1:-1, 2:], data[2:, 2:],
                 data[2:, 1:-1], data[2:, :-2], data[1:-1, :-2], data[:-2, :-2])
            degree = sum(p)
            transitions = sum((a == 0) & (b == 1) for a, b in zip(p, p[1:] + p[:1]))
            masks = ((p[0] * p[2] * p[4], p[2] * p[4] * p[6]) if stage == 0 else
                     (p[0] * p[2] * p[6], p[0] * p[4] * p[6]))
            remove = (center == 1) & (degree >= 2) & (degree <= 6) & (transitions == 1) & (masks[0] == 0) & (masks[1] == 0)
            changed |= bool(remove.any())
            center[remove] = 0
        if not changed:
            break
    return center
