"""Conservative, read-only checks BEFORE AutoCAD creates an incomplete Hatch."""
import math


def polygon_metrics(coordinates):
    """Return area/diagonal for one simple straight polygon; reject touching edges."""
    if len(coordinates) % 2 or not 6 <= len(coordinates) <= 2000:
        raise ValueError("Closed polyline needs 3..1000 vertices")
    values = [float(n) for n in coordinates]
    if not all(math.isfinite(n) and abs(n) <= 1e9 for n in values):
        raise ValueError("Boundary coordinates must be finite and within +/-1e9")
    points = list(zip(values[::2], values[1::2]))
    tol = max(1e-8, math.ulp(max(1.0, *map(abs, values))) * 16)
    edges = list(zip(points, points[1:] + points[:1]))

    def orientation(a, b, c):
        cross = (b[0]-a[0])*(c[1]-a[1]) - (b[1]-a[1])*(c[0]-a[0])
        eps = tol * max(1.0, math.dist(a, b))
        return 1 if cross > eps else -1 if cross < -eps else 0

    def on_segment(a, b, p):
        return (min(a[0], b[0])-tol <= p[0] <= max(a[0], b[0])+tol
                and min(a[1], b[1])-tol <= p[1] <= max(a[1], b[1])+tol)

    def intersects(a, b, c, d):
        o1, o2 = orientation(a, b, c), orientation(a, b, d)
        o3, o4 = orientation(c, d, a), orientation(c, d, b)
        return ((o1*o2 < 0 and o3*o4 < 0)
                or (o1 == 0 and on_segment(a, b, c))
                or (o2 == 0 and on_segment(a, b, d))
                or (o3 == 0 and on_segment(c, d, a))
                or (o4 == 0 and on_segment(c, d, b)))

    for i, (a, b) in enumerate(edges):
        if math.dist(a, b) <= tol:
            raise ValueError("Boundary has a zero-length edge")
        c = edges[(i+1) % len(edges)][1]
        if orientation(a, b, c) == 0 and ((b[0]-a[0])*(c[0]-b[0])
                                                       + (b[1]-a[1])*(c[1]-b[1])) < 0:
            raise ValueError("Adjacent boundary edges overlap/backtrack")
        for j in range(i+1, len(edges)):
            if j == i+1 or (i == 0 and j == len(edges)-1):
                continue
            if intersects(a, b, *edges[j]):
                raise ValueError("Boundary is self-intersecting or self-touching")
    # Translate first: avoid subtracting very large nearly-equal area terms.
    x0, y0 = points[0]
    area = abs(math.fsum((a[0]-x0)*(b[1]-y0) - (b[0]-x0)*(a[1]-y0) for a, b in edges))/2
    xs, ys = values[::2], values[1::2]
    diagonal = math.hypot(max(xs)-min(xs), max(ys)-min(ys))
    if area <= tol * max(1.0, diagonal):
        raise ValueError("Boundary has zero or numerically degenerate area")
    return area, diagonal
