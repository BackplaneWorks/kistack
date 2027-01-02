"""The router's fast search against its plain one, without KiCad.

    PYTHON -m unittest tests/layout-placement/test_grid_router.py

PYTHON: one with the packages of skills/layout-placement/requirements.txt,
for example ~/.cache/kistack/layout-placement/<hash>/bin/python.
`_step(None)` is a plain A* search, one cell at a time. Whatever way `find`
takes, it must give the same path: later nets are routed round it.
"""
import random
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as N

import numpy as np
from shapely.geometry import Point, box

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills/layout-placement/scripts"))
import grid_router as W

RULES = N(track=0.15, clear=0.1, via=0.5, edge=0.2)


def board(pads=(), size=10):
    return {"outline": box(0, 0, size, size), "fixed_copper": [],
            "footprints": [N(pads=[N(net=net, poly=poly, layers=layers)]) for net, poly, layers in pads]}


class Search(unittest.TestCase):
    def test_same_path_as_the_plain_search(self):
        ways = {"none": 0, "back": 0, "step": 0}
        for seed in range(400):
            r = np.random.default_rng(seed)
            h, w = r.integers(8, 40, 2)
            free = np.zeros((2, h, w), bool)
            free[:, 1:-1, 1:-1] = r.random((2, h - 2, w - 2)) > r.choice((0.1, 0.3, 0.42))
            vfree = free[0] & free[1] & (r.random((h, w)) > 0.5)
            goals = np.zeros_like(free)
            if seed % 2:  # the rim, as for a way to the board edge
                goals[:, 1:-1, 1:-1] = free[:, 1:-1, 1:-1]
                goals[:, 2:-2, 2:-2] = False
            else:
                i, j = r.integers(1, h - 3), r.integers(1, w - 3)
                goals[0, i:i + 2, j:j + 2] = True
            at = np.argwhere(goals)
            if not len(at):
                continue
            inside = np.zeros((h, w), bool)
            inside[1:-1, 1:-1] = True
            start = np.sort(r.choice(np.flatnonzero(inside), 3, replace=False))
            args = (free.reshape(-1), vfree.reshape(-1), goals.reshape(-1), int(h), int(w), start,
                    (*map(int, at[:, 1:].min(0)), *map(int, at[:, 1:].max(0))),
                    float(r.choice((5, 20, np.inf))), bool(seed % 3))
            plain, fast = W._Search(*args), W._Search(*args)
            fast.FEW = 0
            want = plain._step(None)[1]
            self.assertEqual(fast.find(), want, f"seed {seed}")
            self.assertEqual(fast.length, plain.length)
            if not hasattr(fast, "dist"):
                continue  # a start that is a goal
            ways["none" if want is None else "back" if fast._flat() else "step"] += 1
        self.assertGreater(min(ways.values()), 20, ways)


class Board(unittest.TestCase):
    def test_a_pad_walled_in_is_told_apart_from_one_that_gets_out(self):
        wall = [("X", box(3, 3, 7, 3.2), ["F.Cu"]), ("X", box(3, 6.8, 7, 7), ["F.Cu"]),
                ("X", box(3, 3, 3.2, 7), ["F.Cu"]), ("X", box(6.8, 3, 7, 7), ["F.Cu"])]
        pad = box(4.8, 4.8, 5.2, 5.2)
        w = W.Witness(board([("A", pad, ["F.Cu"]), *wall]), RULES)
        self.assertIsNone(w.route("A", [pad], "edge", allow_via=False))
        self.assertIsNotNone(w.route("A", [pad], "edge"))

    def test_a_nets_own_copper_is_no_obstacle_and_a_routed_track_is_one(self):
        a, c = box(1, 5, 1.4, 5.4), box(8, 5, 8.4, 5.4)
        b = board([("A", a, ["F.Cu"]), ("A", c, ["F.Cu"]), ("A", Point(5, 5.2).buffer(1), ["F.Cu"])])
        w = W.Witness(b, RULES)
        before = {k: v.copy() for k, v in w.near.items()}
        self.assertAlmostEqual(w.route("A", [a], [(0, c)], allow_via=False), 6.7, delta=0.11)
        x, y = box(5, 1, 5.3, 1.3), box(5, 8, 5.3, 8.3)
        self.assertIsNone(w.route("B", [x], [(0, y)], allow_via=False, max_len_mm=7.5))
        self.assertTrue(all((w.near[k] >= v).all() for k, v in before.items()))


if __name__ == "__main__":
    unittest.main()
