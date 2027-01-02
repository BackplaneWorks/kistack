"""Deterministic grid router used as a routability witness.

Routes use two copper layers (F.Cu = 0, B.Cu = 1). Inner layers are assumed to
be ground planes; tracks and vias the board already has there (2, all inner
layers together) are met only by a new via. Each route keeps clearance to
copper of other nets on its layer; routed tracks and vias become obstacles for
later nets.
"""
import heapq
import math

import numpy as np
import shapely
from shapely.geometry import LineString, Point

# Track width, clearance, via diameter and edge clearance come from the
# board (rules.py), never from defaults here. The grid and the via cost are
# the router's own.
GRID = 0.05
VIA_COST = 12.0
SEARCH_MARGIN = 0.01


class _Search:
    """The shortest path over one window of the grid.

    Which of several equally short paths is taken decides what later nets
    find free, so it is fixed: the one an A* search takes that expands the
    smallest (length + distance to the goals' box, length, cell) first.
    `_step` is that search, one cell at a time. `_flood` measures the length to
    every cell at once with numpy, in rings one grid step wide, and answers
    the long searches: no goal within reach, and the way to the board edge.
    Cells are numbered layer by layer, row by row; the window's rim is closed.
    """
    FEW = 2000  # cells `_step` may expand before the flood is the faster way

    def __init__(self, free, vfree, goals, h, w, start, box, limit, allow_via):
        self.free, self.vfree, self.goals, self.open = free, vfree, goals, free | goals
        self.size, self.w, self.start, self.box = h * w, w, start, box
        self.limit, self.allow_via, self.length = limit, allow_via, None
        # offset, cost, and for a diagonal the two cells of which one must be free
        self.steps = [(di * w + dj, 1.4142 if di and dj else 1.0, di * w, dj) for di, dj in
                      ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (-1, 1), (1, -1), (1, 1))]

    def find(self):
        """The path as a list of cells, or None; `length` in grid steps."""
        done, path = self._step(self.FEW)
        if done:
            return path
        end = self._flood()
        if end is None:
            return None
        return self._back(end) if self._flat() else self._step(None)[1]

    def _step(self, most):
        gi0, gj0, gi1, gj1 = self.box
        w, size, limit = self.w, self.size, self.limit
        free, opened, vfree, goals = (a.tobytes() for a in (self.free, self.open, self.vfree, self.goals))

        def rest(n):
            i, j = divmod(n % size, w)
            di, dj = max(gi0 - i, 0, i - gi1), max(gj0 - j, 0, j - gj1)
            return max(di, dj) + 0.414 * min(di, dj)
        dist = dict.fromkeys(self.start.tolist(), 0.0)
        prev = {}
        pq = [(rest(n), 0.0, n) for n in dist]
        heapq.heapify(pq)
        while pq:
            _, g, n = heapq.heappop(pq)
            if g > dist[n]:
                continue
            if goals[n]:
                self.length = g
                path = [n]
                while path[-1] in prev:
                    path.append(prev[path[-1]])
                return True, path[::-1]
            if g > limit:
                continue
            if most is not None:
                most -= 1
                if most < 0:
                    return False, None
            for off, c, a, b in self.steps:
                nn = n + off
                if not opened[nn] or (a and b and not (free[n + a] or free[n + b])):
                    continue
                ng = g + c
                if ng < dist.get(nn, math.inf):
                    dist[nn] = ng
                    prev[nn] = n
                    heapq.heappush(pq, (ng + rest(nn), ng, nn))
            if self.allow_via and vfree[n % size]:
                nn = n + size if n < size else n - size
                ng = g + VIA_COST
                if free[nn] and ng < dist.get(nn, math.inf):
                    dist[nn] = ng
                    prev[nn] = n
                    heapq.heappush(pq, (ng + rest(nn), ng, nn))
        return True, None

    def _flood(self):
        """The nearest goal, or None. No step is shorter than 1, so the cells
        whose length lies between two whole numbers are final together."""
        dist = self.dist = np.full(2 * self.size, np.inf)
        dist[self.start] = 0.0
        rings = {0: [self.start]}
        k = 0
        while rings:
            if k not in rings:
                k += 1
                continue
            n = np.concatenate(rings.pop(k))
            n = np.unique(n[dist[n] < k + 1])
            g = dist[n]
            end = self.goals[n]
            if end.any():
                n, g = n[end], g[end]
                at = np.lexsort((n, g))[0]
                self.length = float(g[at])
                return int(n[at])
            n, g = n[g <= self.limit], g[g <= self.limit]
            for off, c, a, b in self.steps:
                nn = n + off
                ng = g + c
                ok = self.open[nn] & (ng < dist[nn])
                if a and b:
                    ok &= self.free[n + a] | self.free[n + b]
                self._reach(rings, k + 1, nn[ok], ng[ok])
            if self.allow_via:
                ok = self.vfree[n % self.size]
                nn, ng = (n[ok] + self.size) % (2 * self.size), g[ok] + VIA_COST
                ok = self.free[nn] & (ng < dist[nn])
                self._reach(rings, k + int(VIA_COST), nn[ok], ng[ok])
            k += 1
        return None

    def _reach(self, rings, k, n, g):
        if len(n):
            self.dist[n] = g
            late = g >= k + 1
            for ring, cells in ((k, n[~late]), (k + 1, n[late])):
                if len(cells):
                    rings.setdefault(ring, []).append(cells)

    def _flat(self):
        """Whether every cell the flood measured lies in the goals' box. There
        the A* search goes by length and cell alone, as `_back` takes it."""
        i, j = np.divmod(np.nonzero(self.dist < np.inf)[0] % self.size, self.w)
        gi0, gj0, gi1, gj1 = self.box
        return i.min() >= gi0 and i.max() <= gi1 and j.min() >= gj0 and j.max() <= gj1

    def _back(self, n):
        """The path to a cell: each cell was reached from the first one expanded that gives its length."""
        dist, free, size, path = self.dist, self.free, self.size, [n]
        while dist[n] > 0:
            came = [(dist[n - off], n - off) for off, c, a, b in self.steps
                    if dist[n - off] + c == dist[n] and (not (a and b) or free[n - off + a] or free[n - off + b])]
            p = (n + size) % (2 * size)
            if self.allow_via and self.vfree[n % size] and dist[p] + VIA_COST == dist[n]:
                came.append((dist[p], p))
            n = int(min(came)[1])
            path.append(n)
        return path[::-1]


class Witness:
    def __init__(self, board, rules, tracks=()):
        """tracks: the tracks and vias of ipc_board.routed_copper, as obstacles.
        Its zone fills are not: KiCad refills a zone around a new track."""
        self.b = board
        self.track, self.clear, self.via, self.edge = rules.track, rules.clear, rules.via, rules.edge
        self.outline = board["outline"]
        x0, y0, x1, y1 = self.outline.bounds
        self.x0, self.y0 = x0, y0
        self.nx = int(math.ceil((x1 - x0) / GRID)) + 1
        self.ny = int(math.ceil((y1 - y0) / GRID)) + 1
        xs = x0 + np.arange(self.nx) * GRID
        ys = y0 + np.arange(self.ny) * GRID
        self.X, self.Y = np.meshgrid(xs, ys)
        inner = self.outline.buffer(-(self.edge + self.track / 2))
        self.inside = shapely.contains_xy(inner, self.X, self.Y)
        vinner = self.outline.buffer(-(self.edge + self.via / 2))
        self.via_inside = shapely.contains_xy(vinner, self.X, self.Y)
        ring = inner.difference(self.outline.buffer(-(self.edge + self.track / 2 + 2 * GRID)))
        self.edge_ring = shapely.contains_xy(ring, self.X, self.Y)
        self.ring = np.nonzero(self.edge_ring)
        self.keep = self.outline.buffer(-self.edge + 0.0005)
        # copper by layer: list of (net, polygon)
        self.copper = {0: [], 1: [], 2: []}
        # For each layer and distance that matters, how many pieces of copper
        # come that near to each grid point: a new piece is added once, and a
        # net's own pieces are taken off while that net is routed.
        rt, rv = self.clear + self.track / 2, self.clear + self.via / 2
        self.near = {(la, r): np.zeros(self.X.shape, np.int32) for la, r in ((0, rt), (1, rt), (0, rv), (1, rv), (2, rv))}
        self.own = {}
        self.waiting = []
        for fp in board["footprints"]:
            for p in fp.pads:
                lays = p.layers
                on_f = any(l in ("F.Cu", "*.Cu") for l in lays)
                on_b = any(l in ("B.Cu", "*.Cu") for l in lays)
                if on_f:
                    self._add(0, p.net, p.poly)
                if on_b:
                    self._add(1, p.net, p.poly)
        for layer, net, poly in board["fixed_copper"]:
            if layer == "F.Cu":
                self._add(0, net, poly)
            elif layer == "B.Cu":
                self._add(1, net, poly)
        for net, layers, poly in tracks:
            for layer in {{"F.Cu": 0, "B.Cu": 1}.get(name, 2) for name in layers}:
                self._add(layer, net, poly)
        self.routes = []

    def _add(self, layer, net, poly):
        """One more piece of copper.  It is counted when a route next asks:
        a board whose links are all there already asks for none."""
        self.copper[layer].append((net, poly))
        self.waiting.append((layer, net, poly))

    def _count(self, layer, net, poly):
        for (la, r), near in self.near.items():
            if la != layer:
                continue
            # SEARCH_MARGIN keeps grid paths clear of the exact clearance on
            # diagonals; committed copper is then checked at the exact rule
            win, m = self._window(poly.buffer(r + SEARCH_MARGIN, 8))
            if m is None:
                continue
            near[win] += m
            self.own.setdefault((net, la, r), []).append((win, m))

    def _window(self, geom):
        """The part of the grid round a shape, and which of its points are inside the shape."""
        if geom is None or geom.is_empty:
            return None, None
        minx, miny, maxx, maxy = geom.bounds
        i0 = max(0, int((miny - self.y0) / GRID) - 1)
        i1 = min(self.ny, int((maxy - self.y0) / GRID) + 2)
        j0 = max(0, int((minx - self.x0) / GRID) - 1)
        j1 = min(self.nx, int((maxx - self.x0) / GRID) + 2)
        if i0 >= i1 or j0 >= j1:
            return None, None
        win = np.s_[i0:i1, j0:j1]
        return win, shapely.contains_xy(geom, self.X[win], self.Y[win])

    def _points(self, geom):
        """The grid points inside a shape, as rows and columns."""
        win, m = self._window(geom)
        if m is None:
            return np.zeros(0, int), np.zeros(0, int)
        i, j = np.nonzero(m)
        return i + win[0].start, j + win[1].start

    def _lift(self, net, sign):
        """Take a net's own copper off the counts (-1), or put it back (1)."""
        for (la, r), near in self.near.items():
            for win, m in self.own.get((net, la, r), ()):
                if sign < 0:
                    near[win] -= m
                else:
                    near[win] += m

    def route(self, net, start_polys, goal, allow_via=True, layers_start=(0,), max_len_mm=None):
        """goal: list of (layer, polygon) or the string 'edge'.  Returns path length or None."""
        starts = [self._points(sp) for sp in start_polys]
        si = np.concatenate([i for i, _ in starts]) if starts else np.zeros(0, int)
        sj = np.concatenate([j for _, j in starts]) if starts else np.zeros(0, int)
        if not len(si):
            return None
        limit = math.inf if max_len_mm is None else max_len_mm / GRID
        # no path of that length leaves this window, which has a closed rim
        reach = max(self.nx, self.ny) if max_len_mm is None else int(limit) + 3
        i0, i1 = max(0, si.min() - reach), min(self.ny, si.max() + reach + 1)
        j0, j1 = max(0, sj.min() - reach), min(self.nx, sj.max() + reach + 1)
        win = np.s_[i0:i1, j0:j1]
        h, w = i1 - i0 + 2, j1 - j0 + 2
        free = np.zeros((2, h, w), bool)
        vfree = np.zeros((h, w), bool)
        goals = np.zeros((2, h, w), bool)
        rt, rv = self.clear + self.track / 2, self.clear + self.via / 2
        for piece in self.waiting:
            self._count(*piece)
        self.waiting.clear()
        self._lift(net, -1)
        try:
            for l in (0, 1):
                free[l, 1:-1, 1:-1] = self.inside[win] & (self.near[l, rt][win] == 0)
            if allow_via:
                vfree[1:-1, 1:-1] = self.via_inside[win]
                for l in self.copper:
                    vfree[1:-1, 1:-1] &= self.near[l, rv][win] == 0
            if goal == "edge":
                ri, rj = self.ring
                ends = [np.array([ri[ok], rj[ok]]) for ok in (self.near[l, rt][self.ring] == 0 for l in (0, 1))]
                for l in (0, 1):
                    goals[l, 1:-1, 1:-1] = self.edge_ring[win] & free[l, 1:-1, 1:-1]
            else:
                ends = []
                for l, gp in goal:
                    gi, gj = self._points(gp)
                    ends.append(np.array([gi, gj]))
                    ok = (gi >= i0) & (gi < i1) & (gj >= j0) & (gj < j1)
                    goals[l, gi[ok] - i0 + 1, gj[ok] - j0 + 1] = True
        finally:
            self._lift(net, 1)
        gall = np.concatenate(ends, axis=1)
        if not gall.shape[1]:
            return None
        # the box round all goals, in this window's own rows and columns
        (gi0, gj0), (gi1, gj1) = gall.min(1) - (i0 - 1, j0 - 1), gall.max(1) - (i0 - 1, j0 - 1)
        start = np.unique(np.concatenate([(l * h + si - i0 + 1) * w + sj - j0 + 1 for l in layers_start]))
        s = _Search(free.reshape(-1), vfree.reshape(-1), goals.reshape(-1), h, w, start,
                    (int(gi0), int(gj0), int(gi1), int(gj1)), limit, allow_via)
        path = s.find()
        if path is None:
            return None
        cells = []
        for n in path:
            l, rest = divmod(n, h * w)
            i, j = divmod(rest, w)
            cells.append((l, i + int(i0) - 1, j + int(j0) - 1))
        if not self._commit(net, cells):
            return None
        return s.length * GRID

    def _commit(self, net, path):
        """Build the route's copper, check it keeps the clearance to other
        nets and the edge, and add it only if it does."""
        def xy(n):
            return (self.x0 + n[2] * GRID, self.y0 + n[1] * GRID)

        def seg(pts):
            return LineString(pts).buffer(self.track / 2, 4) if len(pts) > 1 else Point(pts[0]).buffer(self.track / 2, 4)
        pieces, cur, pts = [], path[0][0], []
        for n in path:
            if n[0] != cur:
                if pts:
                    pieces.append((cur, seg(pts)))
                v = Point(xy(n)).buffer(self.via / 2, 12)
                pieces += [(l, v) for l in self.copper]
                cur, pts = n[0], [xy(n)]
            else:
                pts.append(xy(n))
        if pts:
            pieces.append((cur, seg(pts)))
        for layer, g in pieces:
            others = [p for n2, p in self.copper[layer] if n2 != net]
            if (others and shapely.distance(others, g).min() < self.clear - 0.0005) or not self.keep.contains(g):
                return False
        for layer, g in pieces:
            self._add(layer, net, g)
        self.routes.append({"net": net, "cells": len(path)})
        return True
