"""Read a board's placement geometry from KiCad over IPC (kicad-python).

The board must already be open in the KiCad API server (Backplane: call the
kicad_ipc tool with kiapi.common.commands.OpenDocument first).  Positions are
millimetres, y down, as in KiCad.

    from ipc_board import load
    b = load("/path/board.kicad_pcb")          # finds the one server holding that board
                                                # (or set KICAD_API_SOCKET=ipc://...)

The board must be the project's configured one (see _canonical), and
exactly one server may have it open; anything else stops with an error.

Returns a dict with "footprints" (ref, value, x, y, rot, layer, courtyard,
pads), "outline" (shapely Polygon), "fixed_copper" [(layer, net, polygon)]
and "board" (the kipy Board, for edits).
"""
import fnmatch
import glob
import json
import math
import os
import sys

from kipy import KiCad
from kipy.board_types import to_concrete_board_shape
from kipy.errors import ConnectionError as KiCadConnectionError
from kipy.proto.board.board_types_pb2 import BoardLayer, PadType
from kipy.util.board_layer import canonical_name
from shapely import STRtree, make_valid
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import polygonize, unary_union

NM = 1e-6


def _mm(v):
    return (v.x * NM, v.y * NM)


class Pad:
    def __init__(self, ref, num, net, poly, center, layers, through):
        self.ref, self.num, self.net, self.poly, self.center = ref, num, net, poly, center
        self.layers, self.through = layers, through
        self.kind = "thru_hole" if through else "smd"

    @property
    def name(self):
        return f"{self.ref}.{self.num}"


class Footprint:
    def __init__(self, ref, value, x, y, rot, layer, courtyard, pads):
        self.ref, self.value, self.x, self.y, self.rot = ref, value, x, y, rot
        self.layer, self.courtyard, self.pads = layer, courtyard, pads


def _poly_from_polyline(pl):
    pts = [_mm(n.point) for n in pl.nodes if hasattr(n, "point")]
    return Polygon(pts) if len(pts) >= 3 else None


def _shape_segments(shape):
    """Line segments of a board graphic (segment, rectangle, polygon, arc, circle)."""
    if type(shape).__name__ == "BoardShape":
        # footprint graphics arrive as the generic type; get the concrete one
        shape = to_concrete_board_shape(shape)
    t = type(shape).__name__
    if t == "BoardSegment":
        return [(_mm(shape.start), _mm(shape.end))]
    if t == "BoardRectangle":
        (x0, y0), (x1, y1) = _mm(shape.top_left), _mm(shape.bottom_right)
        return [((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))]
    if t == "BoardArc":
        s, m, e = _mm(shape.start), _mm(shape.mid), _mm(shape.end)
        return [(s, m), (m, e)]
    if t == "BoardCircle":
        c = _mm(shape.center)
        r = math.dist(c, _mm(shape.radius_point))
        pts = [(c[0] + r * math.cos(k * math.pi / 16), c[1] + r * math.sin(k * math.pi / 16)) for k in range(32)]
        return list(zip(pts, pts[1:] + pts[:1]))
    if t == "BoardPolygon":
        out = []
        for pwh in shape.polygons:
            pts = [_mm(n.point) for n in pwh.outline.nodes if hasattr(n, "point")]
            out += list(zip(pts, pts[1:] + pts[:1]))
        return out
    raise ValueError(f"unhandled board shape {t}")


def _polys(segs):
    lines = [LineString([a, b]) for a, b in segs if a != b]
    return list(polygonize(unary_union(lines))) if lines else []


def _open_board(k):
    d = k.get_board().document
    return os.path.realpath(os.path.join(d.project.path, d.board_filename))


def _canonical(board_path):
    """Refuse a board that is not the project's configured one.

    The nearest .backplane.json above the board names the project's board
    (its "pcb", else the board beside its "project"). A different board is
    refused unless LAYOUT_PLACEMENT_ALTERNATE=1 says the user asked for an
    alternate or experimental copy. Both the path as given and the file it
    resolves to are checked, so a symbolic link does not hide the project.
    Without a .backplane.json there is nothing to check against."""
    target = os.path.realpath(board_path)
    for start in dict.fromkeys((os.path.abspath(board_path), target)):
        _canonical_from(start, target)


def _canonical_from(start, target):
    d = os.path.dirname(start)
    while True:
        cfg = os.path.join(d, ".backplane.json")
        if os.path.isfile(cfg):
            break
        up = os.path.dirname(d)
        if up == d:
            return
        d = up
    try:
        with open(cfg) as f:
            j = json.load(f)
    except (OSError, ValueError) as e:
        raise SystemExit(f"{cfg} is unreadable ({e}); fix it before editing the board")
    want = None
    if isinstance(j.get("pcb"), str):
        want = os.path.realpath(os.path.join(d, j["pcb"]))
    elif isinstance(j.get("project"), str):
        want = os.path.realpath(os.path.splitext(os.path.join(d, j["project"]))[0] + ".kicad_pcb")
    if want is None or want == target or os.environ.get("LAYOUT_PLACEMENT_ALTERNATE") == "1":
        return
    raise SystemExit(f"{target} is not the project's board ({want}, from {cfg}). "
                     "Work on the configured board, or set LAYOUT_PLACEMENT_ALTERNATE=1 "
                     "only when the user asked for an alternate board.")


# The actor KiCad attributes these edits to (their own undo group and change log entry):
# the agent's thread when Backplane runs it.
CLIENT = os.environ.get("BACKPLANE_KICAD_ACTOR") or "works.backplane.placement"


def _glob_sockets(pat):
    """Sockets whose path matches a pattern. On Windows KiCad's ipc:// socket
    is a named pipe with that path as its name, not a file, so the pipes are
    listed instead."""
    if os.name != "nt":
        return glob.glob(pat)
    return fnmatch.filter(os.listdir("\\\\.\\pipe\\"), os.path.normpath(pat))


def _sockets():
    """Backplane's KiCad sockets: under $XDG_RUNTIME_DIR/backplane/kicad, or
    <Backplane home>/run/kicad where there is no runtime directory (macOS)."""
    if os.environ.get("LAYOUT_PLACEMENT_SOCKETS"):
        pats = [os.environ["LAYOUT_PLACEMENT_SOCKETS"]]
    else:
        roots = [os.environ.get("XDG_RUNTIME_DIR")]
        if hasattr(os, "getuid"):  # not on Windows
            roots.append(f"/run/user/{os.getuid()}")
        # live.sock: the open (co-editing) KiCad editor's socket, published by Backplane while
        # the person has the project open; edits there land live beside theirs
        pats = [os.path.join(r, "backplane", "kicad", "*", n) for r in roots if r
                for n in ("live.sock", "api.sock")]
        homes = [os.environ.get("BACKPLANE_HOME")]  # never 0.14's ~/.backplane-bend: a stale home
        pats += [os.path.join(h, "run", "kicad", "*", "api.sock") for h in homes if h]
    return sorted({os.path.realpath(p) for pat in pats for p in _glob_sockets(pat)})


def find_socket(board_path):
    """The API socket of the one KiCad server that has this board open.

    KICAD_API_SOCKET names a socket; the server behind it must have this
    board open. Otherwise every Backplane server is asked, and exactly one
    may have the board open: none or several is an error, never a guess.
    LAYOUT_PLACEMENT_SOCKETS replaces the glob of Backplane's sockets (tests)."""
    if not board_path:
        raise SystemExit("name the board (.kicad_pcb); the scripts never pick one")
    target = os.path.realpath(board_path)
    _canonical(board_path)
    env = os.environ.get("KICAD_API_SOCKET")
    if env:
        try:
            path = _open_board(KiCad(socket_path=env, client_name=CLIENT, timeout_ms=15000))
        except Exception as e:
            raise SystemExit(f"KICAD_API_SOCKET={env}: no board answers ({type(e).__name__}: {e})")
        if path != target:
            raise SystemExit(f"KICAD_API_SOCKET={env} has {path} open, not {target}: refusing")
        return env
    seen, hits, dead, failed = [], [], 0, 0
    for sock in _sockets():
        try:
            path = _open_board(KiCad(socket_path="ipc://" + sock, client_name=CLIENT,
                                     timeout_ms=15000))
        except Exception as e:
            seen.append(f"{sock}: {type(e).__name__}: {e}")
            # a connection error: nothing answered in time; anything else: it answered, but the
            # board query failed (no board open there, an API error, a reply that did not decode)
            if isinstance(e, KiCadConnectionError):
                dead += 1
            else:
                failed += 1
            continue
        seen.append(f"{sock}: {path}")
        if path == target:
            hits.append("ipc://" + sock)
    if len(hits) == 1:
        return hits[0]
    if hits:
        raise SystemExit(f"{len(hits)} KiCad servers have {board_path} open; only one may. Servers:\n  "
                         + "\n  ".join(seen))
    # Backplane's KiCad servers end themselves when idle (a headless one after 10 minutes,
    # `--idle-exit 600`), and an exited one can leave its socket file behind
    raise SystemExit(f"no KiCad API server has {board_path} open. Backplane's KiCad servers stop by "
                     "themselves when idle; one kicad_edit call on the board (e.g. "
                     "{ops: [{find: ...}], save: false}) starts one and opens the board again, or open "
                     "it with kicad_ipc OpenDocument, or set KICAD_API_SOCKET."
                     + (f" {dead} socket(s) refused the connection or did not answer: a stale socket of a"
                        " KiCad that has exited, or one too busy to answer." if dead else "")
                     + (f" {failed} server(s) answered but the board query failed: no board open there"
                        " (open it with kicad_ipc OpenDocument), or the error shown." if failed else "")
                     + " Servers seen:\n  " + "\n  ".join(seen or ["none"]))


def load(board_path, socket=None):
    if socket:
        _canonical(board_path)
    sock = socket or find_socket(board_path)
    k = KiCad(socket_path=sock, client_name=CLIENT, timeout_ms=30000)
    # the board this connection works on, checked again here: the server
    # may have opened another since find_socket looked
    board = k.get_board()
    d = board.document
    if os.path.realpath(os.path.join(d.project.path, d.board_filename)) != os.path.realpath(board_path):
        raise SystemExit(f"{sock} does not have {board_path} open now: refusing")
    fps_raw = board.get_footprints()
    pads_raw = board.get_pads()
    front = board.get_pad_shapes_as_polygons(pads_raw, BoardLayer.BL_F_Cu)
    back = board.get_pad_shapes_as_polygons(pads_raw, BoardLayer.BL_B_Cu)
    pad_poly = {}
    for p, pf, pb in zip(pads_raw, front, back):
        # the shape query answers for any layer, so take the copper layers from the padstack
        through = p.pad_type in (PadType.PT_PTH, PadType.PT_NPTH)
        lays = set(p.padstack.layers)
        on_f = through or BoardLayer.BL_F_Cu in lays
        on_b = through or BoardLayer.BL_B_Cu in lays
        if not (on_f or on_b):
            # paste- or mask-only apertures (KiCad library footprints have them): no copper
            pad_poly[p.id.value] = (None, False, False, False)
            continue
        pl = pf if on_f else pb
        g = _poly_from_polyline(pl.outline) if pl is not None else None
        pad_poly[p.id.value] = (g, on_f, on_b, through)
    fps = []
    for f in fps_raw:
        ref = f.reference_field.text.value
        crt_layer = BoardLayer.BL_B_CrtYd if f.layer == BoardLayer.BL_B_Cu else BoardLayer.BL_F_CrtYd
        segs = []
        for it in f.definition.items:
            if getattr(it, "layer", None) == crt_layer and type(it).__name__ != "BoardText":
                segs += _shape_segments(it)
        crt = _polys(segs)
        pads = []
        for p in f.definition.pads:
            g, on_f, on_b, through = pad_poly.get(p.id.value, (None, False, False, False))
            if g is None:
                continue
            layers = (["F.Cu"] if on_f else []) + (["B.Cu"] if on_b else [])
            pads.append(Pad(ref, p.number, p.net.name or None, g, _mm(p.position), layers, through))
        fps.append(Footprint(ref, f.value_field.text.value, f.position.x * NM, f.position.y * NM,
                             f.orientation.degrees, "B.Cu" if f.layer == BoardLayer.BL_B_Cu else "F.Cu",
                             unary_union(crt) if crt else None, pads))
    edge, fixed = [], []
    for s in board.get_shapes():
        if s.layer == BoardLayer.BL_Edge_Cuts:
            edge += _shape_segments(s)
        elif s.layer in (BoardLayer.BL_F_Cu, BoardLayer.BL_B_Cu) and s.net and s.net.name:
            for poly in _polys(_shape_segments(s)):
                fixed.append(("F.Cu" if s.layer == BoardLayer.BL_F_Cu else "B.Cu", s.net.name, poly))
    missing = [f.ref for f in fps if f.courtyard is None]
    if missing:
        print("warning: no courtyard read for " + " ".join(missing), file=sys.stderr)
    outl = _polys(edge)
    return {"footprints": fps, "outline": max(outl, key=lambda p: p.area) if outl else None,
            "fixed_copper": fixed, "board": board, "path": os.path.realpath(board_path)}


COPPER = [BoardLayer.BL_F_Cu, *range(BoardLayer.BL_In1_Cu, BoardLayer.BL_In30_Cu + 1), BoardLayer.BL_B_Cu]


def _layer_names(first, last):
    """Names of the copper layers from one to another, both included."""
    i, j = sorted((COPPER.index(first), COPPER.index(last)))
    return {canonical_name(la) for la in COPPER[i:j + 1]}


def _track_line(t):
    """A track's centre line; an arc is sampled every 5 degrees or finer."""
    s, e = _mm(t.start), _mm(t.end)
    c = t.center() if type(t).__name__ == "ArcTrack" else None
    if c is None:
        return LineString([s, e]) if s != e else Point(s)
    c, m = _mm(c), _mm(t.mid)
    a0, am, a1 = (math.atan2(p[1] - c[1], p[0] - c[0]) for p in (s, m, e))
    sweep = (a1 - a0) % (2 * math.pi)
    if (am - a0) % (2 * math.pi) > sweep:  # the middle point is on the other way round
        sweep -= 2 * math.pi
    n = max(2, math.ceil(abs(sweep) / math.radians(5)))
    r = math.dist(c, s)
    return LineString([s, *((c[0] + r * math.cos(a0 + sweep * k / n), c[1] + r * math.sin(a0 + sweep * k / n))
                            for k in range(1, n)), e])


def _net_name(item):
    return item.net.name or None if item.net else None


def _zone_fills(board):
    """The filled areas of the board's netted zones, as last filled."""
    out, unfilled = [], 0
    for z in board.get_zones():
        if z.is_rule_area() or not _net_name(z):
            continue
        fills = [(la, p) for la, ps in z.filled_polygons.items() for p in ps]
        unfilled += not fills
        for la, p in fills:
            g = _poly_from_polyline(p.outline)
            if g is None or la not in COPPER:
                continue
            holes = [make_valid(h) for h in map(_poly_from_polyline, p.holes) if h is not None]
            out.append((_net_name(z), {canonical_name(la)}, make_valid(g).difference(unary_union(holes))))
    if unfilled:
        print(f"warning: {unfilled} zones are not filled and connect nothing here; fill them and run again",
              file=sys.stderr)
    return out


def routed_copper(b):
    """The copper that routing has put on the board: (tracks and vias, zone
    fills), each a list of (net or None, layer names, polygon)."""
    board = b["board"]
    tracks = [(_net_name(t), {canonical_name(t.layer)}, _track_line(t).buffer(t.width * NM / 2))
              for t in board.get_tracks()]
    for v in board.get_vias():
        d = v.padstack.drill
        tracks.append((_net_name(v), _layer_names(d.start_layer, d.end_layer),
                       Point(_mm(v.position)).buffer(v.diameter * NM / 2)))
    return tracks, _zone_fills(board)


def copper_groups(b, copper):
    """Which pads the board's copper already joins: {id(pad): group}. Two
    pieces of one net are joined when they touch on a layer they share.
    copper: (net or None, layer names, polygon), as routed_copper gives it."""
    every = _layer_names(COPPER[0], COPPER[-1])
    pads = [p for fp in b["footprints"] for p in fp.pads if p.net]
    items = [(p.net, every if p.through else set(p.layers), p.poly) for p in pads]
    items += [(net, {layer}, poly) for layer, net, poly in b["fixed_copper"]]
    items += [c for c in copper if c[0]]
    root = list(range(len(items)))

    def find(i):
        while root[i] != i:
            root[i] = root[root[i]]
            i = root[i]
        return i
    bynet = {}
    for i, it in enumerate(items):
        bynet.setdefault(it[0], []).append(i)
    for ids in bynet.values():
        polys = [items[i][2] for i in ids]
        for j, k in STRtree(polys).query(polys, predicate="intersects").T:
            if j < k and items[ids[j]][1] & items[ids[k]][1]:
                root[find(ids[j])] = find(ids[k])
    return {id(p): find(i) for i, p in enumerate(pads)}


def by_ref(b):
    return {fp.ref: fp for fp in b["footprints"]}


def need(fps, ref, path):
    if ref not in fps:
        raise SystemExit(f"no footprint {ref} on {path}")
    return fps[ref]


def pads_by_net(b):
    d = {}
    for fp in b["footprints"]:
        for p in fp.pads:
            if p.net:
                d.setdefault(p.net, []).append(p)
    return d
