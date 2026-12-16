"""Area loads on beam grids, and beam-relative ranges of line loads.

A roof or floor framed as a beam grid has no plates, so a pressure in kN/m2
cannot go onto a surface - it has to become line loads on the members that
frame each field. This module does that on the translated model, because only
there do the members exist that a beam was split into (one per field edge).

The panels are the faces of the planar graph that the horizontal members of
one level form. Each panel hands its load to its edges:

- a rectangle by the 45-degree rule, as the uniform load of equal total
  (square of side l: q*l/4 on each edge),
- any other shape by the centroid rule: each edge carries the triangle
  between it and the centroid (for a square this is the same q*l/4).

The total is conserved either way - the loads on the edges add up to pressure
times panel area - which is what makes the result checkable at a glance.

Which panels are loaded is decided in plan: a panel is in when its centroid
lies inside the regions by the even-odd rule, so an outline plus an inner
curve is the ring between them (a canopy around a supported field).

A one-way span (``span="x"`` or ``"y"``: decking, joists or a secondary
structure that bears on two girders only) replaces the rule for rectangles
with sides along x and y: the load goes to the two sides across the span, none
to the other two. Each region is then a loaded part of its panel, clipped to
it - a cell of an open bay - and hands its load to the two sides by the lever
rule (its centre nearer one side, that side carries more), spread along them
over the stretch it covers. Regions add up there (no even-odd); a region that
is no such rectangle loads its whole panel when it holds the centroid.

Pure Python, no Rhino and no Python 3.10 syntax: it runs inside Rhino too.
"""

import math


def _signed_area(points):
    area = 0.0
    for i in range(len(points)):
        x0, y0 = points[i][0], points[i][1]
        x1, y1 = points[(i + 1) % len(points)][0], points[(i + 1) % len(points)][1]
        area += x0 * y1 - x1 * y0
    return 0.5 * area


def _centroid(points):
    a = _signed_area(points)
    if abs(a) < 1e-12:
        n = float(len(points))
        return (sum(p[0] for p in points) / n, sum(p[1] for p in points) / n)
    cx = cy = 0.0
    for i in range(len(points)):
        x0, y0 = points[i][0], points[i][1]
        x1, y1 = points[(i + 1) % len(points)][0], points[(i + 1) % len(points)][1]
        cross = x0 * y1 - x1 * y0
        cx += (x0 + x1) * cross
        cy += (y0 + y1) * cross
    return (cx / (6.0 * a), cy / (6.0 * a))


def point_in_regions(point, regions):
    """Even-odd test in plan: inside an odd number of the closed polygons."""
    x, y = point[0], point[1]
    inside = False
    for polygon in regions:
        n = len(polygon)
        for i in range(n):
            x0, y0 = polygon[i][0], polygon[i][1]
            x1, y1 = polygon[(i + 1) % n][0], polygon[(i + 1) % n][1]
            if (y0 > y) != (y1 > y):
                if x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
                    inside = not inside
    return inside


# --- the level ----------------------------------------------------------------

def level_members(model, level=None, tol=1e-3, band=None, slope=None):
    """Horizontal beam members of one level: (z, [(member, start, end), ...]).

    Without `level` the highest level that carries horizontal members is
    taken - the roof. Rigid links and couplings are left out: they frame no
    field.

    A shaped roof (a folded or landscaped beam grid) has no single level:
    `slope` admits members rising up to that much per metre in plan as
    "horizontal", and `band` takes every such member whose mid-height lies
    within that depth below the level (the highest, unless given). The fields
    are found in plan either way; without both the behaviour is unchanged.
    """
    nodes = {node.id: node.point for node in model.nodes}
    flat = tol if slope is None else None
    horizontal = []
    for member in model.members:
        if getattr(member, "member_type", "BEAM") != "BEAM":
            continue
        a, b = nodes.get(member.node_start), nodes.get(member.node_end)
        if a is None or b is None:
            continue
        plan = math.hypot(b[0] - a[0], b[1] - a[1])
        if plan < tol:
            continue
        rise = abs(a[2] - b[2])
        if (flat is not None and rise > flat) or (flat is None and rise > slope * plan + tol):
            continue
        horizontal.append((member, a, b))
    if not horizontal:
        return None, []
    if level is None:
        level = max(0.5 * (a[2] + b[2]) for _, a, b in horizontal)
    depth = tol if band is None else max(float(band), tol)
    return level, [(m, a, b) for m, a, b in horizontal
                   if -depth <= 0.5 * (a[2] + b[2]) - level <= tol]


# --- the panels -----------------------------------------------------------------

def find_panels(edges, tol=1e-3):
    """The bounded faces of a planar graph.

    `edges` is a list of (member_id, start, end) with 3D points; ends closer
    than `tol` are one node. Returns (panels, pruned): each panel a dict with
    the counter-clockwise `points` and the `edges` [(member_id, a, b), ...]
    along them; `pruned` counts the dangling edges removed first (a member
    with a free end frames no field).
    """
    keys = {}
    positions = []

    def key_of(p):
        k = (int(round(p[0] / tol)), int(round(p[1] / tol)))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                hit = keys.get((k[0] + dx, k[1] + dy))
                if hit is not None:
                    return hit
        keys[k] = len(positions)
        positions.append((p[0], p[1]))
        return keys[k]

    adjacency = {}
    for member_id, a, b in edges:
        u, v = key_of(a), key_of(b)
        if u == v:
            continue
        adjacency.setdefault(u, {})[v] = member_id
        adjacency.setdefault(v, {})[u] = member_id

    # Dangling edges first: a tree branch would show up as a spike in a face.
    pruned = 0
    changed = True
    while changed:
        changed = False
        for u in list(adjacency):
            if len(adjacency[u]) == 1:
                (v,) = adjacency[u].keys()
                del adjacency[v][u]
                del adjacency[u]
                pruned += 1
                changed = True
            elif not adjacency[u]:
                del adjacency[u]

    def angle(u, v):
        return math.atan2(positions[v][1] - positions[u][1], positions[v][0] - positions[u][0])

    ordered = {u: sorted(nbrs, key=lambda v, u=u: angle(u, v)) for u, nbrs in adjacency.items()}

    visited = set()
    panels = []
    for u in ordered:
        for v in ordered[u]:
            if (u, v) in visited:
                continue
            loop = []
            a, b = u, v
            while (a, b) not in visited:
                visited.add((a, b))
                loop.append((a, b))
                around = ordered[b]
                i = around.index(a)
                # The neighbour just before `a` in counter-clockwise order:
                # the face on the left of a->b, closed counter-clockwise.
                a, b = b, around[i - 1]
            points = [positions[s] for s, _ in loop]
            if _signed_area(points) <= 1e-9:
                continue  # the outer face, or a degenerate one
            panels.append({
                "points": points,
                "edges": [(adjacency[s][t], positions[s], positions[t]) for s, t in loop],
            })
    return panels, pruned


def _sides(points, tol=1e-6):
    """Corner indices of a polygon, collinear vertices dropped."""
    n = len(points)
    corners = []
    for i in range(n):
        p0, p1, p2 = points[i - 1], points[i], points[(i + 1) % n]
        cross = (p1[0] - p0[0]) * (p2[1] - p1[1]) - (p1[1] - p0[1]) * (p2[0] - p1[0])
        scale = math.hypot(p1[0] - p0[0], p1[1] - p0[1]) * math.hypot(p2[0] - p1[0], p2[1] - p1[1])
        if scale and abs(cross) / scale > tol:
            corners.append(i)
    return corners


def edge_widths(panel):
    """Tributary width per panel edge: line load = pressure * width.

    Returns (widths parallel to panel['edges'], rule) with rule '45deg' for a
    rectangle and 'centroid' otherwise.
    """
    points = panel["points"]
    corners = _sides(points)
    if len(corners) == 4:
        c = [points[i] for i in corners]
        sides = [(c[k], c[(k + 1) % 4]) for k in range(4)]
        lengths = [math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in sides]
        right = True
        for k in range(4):
            a, b = sides[k]
            _, d = sides[(k + 1) % 4]
            dot = (b[0] - a[0]) * (d[0] - b[0]) + (b[1] - a[1]) * (d[1] - b[1])
            if abs(dot) > 1e-6 * lengths[k] * lengths[(k + 1) % 4]:
                right = False
        if right:
            s = min(lengths)
            ab = lengths[0] * lengths[1]
            t_short = s * s / 4.0
            t_long = (ab - 2.0 * t_short) / 2.0
            # Which side each edge lies on: walk the corners in order.
            widths = []
            side = -1
            corner_set = set(corners)
            first = corners[0]
            for k in range(len(points)):
                index = (first + k) % len(points)
                if index in corner_set:
                    side += 1
                length = lengths[side]
                total = t_short if abs(length - s) < 1e-9 * max(1.0, s) else t_long
                widths.append((index, total / length))
            by_index = dict(widths)
            return [by_index[i] for i in range(len(points))], "45deg"

    centroid = _centroid(points)
    widths = []
    for (_, a, b) in panel["edges"]:
        length = math.hypot(b[0] - a[0], b[1] - a[1])
        # Height of the triangle (a, b, centroid) over the edge.
        cross = (b[0] - a[0]) * (centroid[1] - a[1]) - (b[1] - a[1]) * (centroid[0] - a[0])
        widths.append(abs(cross) / length / 2.0 if length else 0.0)
    return widths, "centroid"


SPANS = ("x", "y")


def axis_rectangle(points, tol=1e-6):
    """``(x0, y0, x1, y1)`` of a polygon that is a rectangle with sides along x and y
    (collinear vertices allowed), else None."""
    corners = [points[i] for i in _sides(points)]
    if len(corners) != 4:
        return None
    xs = sorted(set(round(p[0] / tol) * tol for p in corners))
    ys = sorted(set(round(p[1] / tol) * tol for p in corners))
    if len(xs) != 2 or len(ys) != 2:
        return None
    return xs[0], ys[0], xs[1], ys[1]


def one_way_widths(panel, span, pieces=None, tol=1e-3):
    """Tributary widths per panel edge for a one-way span: line load = pressure * width.

    ``span`` "x" or "y"; ``pieces`` the loaded parts of the panel as
    ``(x0, y0, x1, y1)`` (None: all of it). Each piece's load goes to the two
    sides across the span, by the lever rule, spread over the stretch of them it
    covers. Returns ``(widths, area)``, or None for a panel that is not a
    rectangle along x and y.
    """
    rect = axis_rectangle(panel["points"])
    if rect is None or span not in SPANS:
        return None
    a = 0 if span == "x" else 1  # the span's axis; the bearing sides lie across it
    lo, hi = (rect[0], rect[2]) if a == 0 else (rect[1], rect[3])
    length = hi - lo
    widths = [0.0] * len(panel["edges"])
    area = 0.0
    for x0, y0, x1, y1 in pieces or [rect]:
        s0, s1, c0, c1 = (x0, x1, y0, y1) if a == 0 else (y0, y1, x0, x1)
        piece = (s1 - s0) * (c1 - c0)
        if piece <= 0:
            continue
        area += piece
        centre = 0.5 * (s0 + s1)
        for side, share in ((lo, (hi - centre) / length), (hi, (centre - lo) / length)):
            for k, (_member, p, q) in enumerate(panel["edges"]):
                if abs(p[a] - side) > tol or abs(q[a] - side) > tol:
                    continue
                e0, e1 = sorted((p[1 - a], q[1 - a]))
                overlap = min(e1, c1) - max(e0, c0)
                if overlap > 0 and e1 > e0:
                    widths[k] += piece * share * overlap / (c1 - c0) / (e1 - e0)
    return widths, area


def _pieces(rect, regions):
    """The parts of a panel (``rect``) the regions load: each rectangular region clipped to it;
    a region of any other shape the whole panel if it holds the centre. None: nothing."""
    pieces = []
    centre = (0.5 * (rect[0] + rect[2]), 0.5 * (rect[1] + rect[3]))
    for region in regions:
        r = axis_rectangle(region)
        if r is None:
            if point_in_regions(centre, [region]):
                pieces.append(rect)
            continue
        clip = (max(r[0], rect[0]), max(r[1], rect[1]), min(r[2], rect[2]), min(r[3], rect[3]))
        if clip[2] - clip[0] > 1e-9 and clip[3] - clip[1] > 1e-9:
            pieces.append(clip)
    return pieces or None


def distribute_area_load(model, pressure, regions=None, level=None, tol=1e-3, band=None, slope=None, span=None):
    """Line loads on the members framing the loaded panels.

    Parameters
    ----------
    model : StructuralModel
    pressure : sequence of 3 floats
        kN/m2 as a vector; (0, 0, -3) is 3 kN/m2 downward.
    regions : list of polygons, optional
        Plan polygons [(x, y[, z]), ...] in metres. Even-odd; none = every
        panel of the level.
    level : float, optional
        z of the beam grid in metres. None = the highest one.
    band, slope : float, optional
        For a shaped roof, see :func:`level_members`: members rising up to
        `slope` per metre, mid-height within `band` below the level.

    Returns
    -------
    (loads, info)
        loads: {member_id: (fx, fy, fz)} in kN/m, summed over the panels.
        info: what was found and how much went where; ``info["fields"]`` the
        loaded fields, each ``{"points", "edges", "nodes", "members"}`` (plan
        corners, the edges as (member id, a, b), the corner node ids and the
        members along it) - what a backend needs to carry the area itself.
    """
    z, members = level_members(model, level=level, tol=tol, band=band, slope=slope)
    info = {"level": z, "panels": 0, "panels_loaded": 0, "area": 0.0, "total": 0.0,
            "members": 0, "pruned": 0, "rules": {}, "fields": []}
    if not members:
        return {}, info
    edges = [(m.id, a, b) for m, a, b in members]
    by_id = {m.id: (m, a, b) for m, a, b in members}
    panels, pruned = find_panels(edges, tol=tol)
    info["panels"] = len(panels)
    info["pruned"] = pruned

    px, py, pz = float(pressure[0]), float(pressure[1]), float(pressure[2])
    magnitude = math.sqrt(px * px + py * py + pz * pz)
    loads = {}
    for panel in panels:
        rect = axis_rectangle(panel["points"]) if span else None
        if rect is not None:
            pieces = _pieces(rect, regions) if regions else [rect]
            if not pieces:
                continue
            widths, area = one_way_widths(panel, span, pieces, tol=tol)
            rule = "one-way " + span
            whole = all(p == rect for p in pieces) and len(pieces) == 1
        else:
            if regions and not point_in_regions(_centroid(panel["points"]), regions):
                continue
            widths, rule = edge_widths(panel)
            if span:
                rule += " (not a rectangle along x and y)"
            area = _signed_area(panel["points"])
            whole = True
        info["rules"][rule] = info["rules"].get(rule, 0) + 1
        info["panels_loaded"] += 1
        info["area"] += area
        for (member_id, a, b), width in zip(panel["edges"], widths):
            if not width:
                continue  # an edge along a one-way span carries nothing: no load on it
            f = loads.get(member_id, (0.0, 0.0, 0.0))
            loads[member_id] = (f[0] + px * width, f[1] + py * width, f[2] + pz * width)
        if whole:
            info["fields"].append(_field_record(panel, by_id, tol))
        else:
            info["partial"] = info.get("partial", 0) + 1
    info["total"] = magnitude * info["area"]
    info["members"] = len(loads)
    return loads, info


def _field_record(panel, by_id, tol):
    """A loaded field as plain data: plan corners, edges, corner node ids, members."""
    nodes = []
    for member_id, a, _b in panel["edges"]:
        member, p, q = by_id[member_id]
        start = math.hypot(p[0] - a[0], p[1] - a[1]) <= max(tol, 1e-6) * 2
        nodes.append(member.node_start if start else member.node_end)
    return {
        "points": [[x, y] for x, y in panel["points"]],
        "edges": [[member_id, [a[0], a[1]], [b[0], b[1]]] for member_id, a, b in panel["edges"]],
        "nodes": nodes,
        "members": [member_id for member_id, _a, _b in panel["edges"]],
    }


def area_load_specs(regions, pressures, load_cases, level=None, band=None, transfer=False, spans=None):
    """The Area Load component's descriptions: a pressure and a load case per region.

    ``pressures`` and ``load_cases`` are matched to ``regions`` by index, as
    Grasshopper matches lists: a shorter list repeats its last item, so one
    pressure and one load case load every region alike. Regions with the same
    pressure and load case make one description, the even-odd rule among them
    (an outline and an inner curve stay a ring). Pattern loading is a load case
    per group of regions.

    Parameters
    ----------
    regions : list of polygons
        Plan polygons [(x, y, z), ...] in document units; empty = the whole level.
    pressures : list of (x, y, z)
        kN/m2 as vectors.
    load_cases : list
        Objects with ``id`` and ``name`` (TektonLoadCase), or None for case 1.
    level, band, transfer
        As the component's inputs, the same for every description.
    spans : list, optional
        A span per region, matched as the pressures: "x" or "y" for a one-way
        span (see the module), None or "" for the 45-degree rule.

    Returns
    -------
    list of dict
        One description per (pressure, load case), in the order they first appear.
    """
    pressures = [p for p in pressures or [] if p is not None]
    cases = list(load_cases or []) or [None]
    if not pressures:
        raise ValueError("no pressure")
    if not regions and (len(pressures) > 1 or len(cases) > 1):
        raise ValueError("a pressure or load case per region needs the regions")

    def pick(values, i):
        return values[min(i, len(values) - 1)]

    spans = [str(v).strip().lower() if v else None for v in (spans or [])] or [None]
    for value in spans:
        if value is not None and value not in SPANS:
            raise ValueError("span is 'x', 'y' or empty, not {!r}".format(value))
    if not regions and len(spans) > 1:
        raise ValueError("a span per region needs the regions")

    specs, by_key = [], {}
    for i in range(max(len(regions or []), 1)):
        pressure = [float(v) for v in pick(pressures, i)]
        case = pick(cases, i)
        case_id = getattr(case, "id", 1)
        span = pick(spans, i)
        key = (tuple(pressure), case_id, span)
        if key not in by_key:
            by_key[key] = {
                "kind": "area",
                "regions": [],
                "pressure": pressure,
                "load_case_id": case_id,
                "level": None if level is None else float(level),
                "band": None if band is None else float(band),
                "transfer_surface": bool(transfer),
                "name": getattr(case, "name", None),
                "span": span,
            }
            specs.append(by_key[key])
        if regions:
            by_key[key]["regions"].append(regions[i])
    return specs


def apply_area_load(structural, load, to_meters=1.0, report=None):
    """Put one authored area load onto a translated model: member loads, plus the area itself.

    ``load`` is the Area Load component's description (``pressure``,
    ``load_case_id``, ``regions``, ``level``, ``band``, ``slope``,
    ``transfer_surface``, ``name``), lengths in document units scaled by
    ``to_meters``. Appends :class:`StructuralMemberLoad` s (every backend
    takes those) and one :class:`StructuralAreaLoad` naming them and the
    fields, so a backend that can carry the area itself - RFEM's load transfer
    surface - may do so instead. Returns the info of :func:`distribute_area_load`.

    Plain Python 3.9: it runs inside Rhino (Tekton Apply Loads).
    """
    from compas.geometry import Vector

    from tekton_core.core.model import StructuralAreaLoad
    from tekton_core.core.model import StructuralMemberLoad

    report = report if report is not None else []
    regions = [[[c * to_meters for c in point] for point in polygon] for polygon in load.get("regions") or []]
    level = load.get("level")
    level = None if level is None else level * to_meters
    band = load.get("band")
    band = None if band is None else band * to_meters
    slope = load.get("slope")
    if band is not None and slope is None:
        slope = 0.25  # a shaped roof's girders rise a little; columns and braces do not pass
    case = load.get("load_case_id", 1)
    span = load.get("span")
    line_loads, info = distribute_area_load(
        structural, load["pressure"], regions=regions or None, level=level, band=band, slope=slope, span=span)
    transfer = bool(load.get("transfer_surface", False))
    if transfer and info.get("partial"):
        # A load transfer surface loads a whole field; a cell of one cannot be.
        report.append("Area load LC {}: {} field(s) loaded only in part (cells of an open bay) - "
                      "member loads instead of load transfer surfaces.".format(case, info["partial"]))
        transfer = False

    next_id = max([m.id for m in structural.member_loads] or [0]) + 1
    ids = []
    for member_id, force in sorted(line_loads.items(), key=lambda kv: str(kv[0])):
        if not any(force):
            continue
        structural.member_loads.append(StructuralMemberLoad(id=next_id, member_id=member_id, load_case_id=case,
                                                            force=Vector(*force)))
        ids.append(next_id)
        next_id += 1
    if ids:
        areas = getattr(structural, "area_loads", None)
        if areas is None:  # a model serialised before area loads existed
            structural.area_loads = areas = []
        areas.append(StructuralAreaLoad(
            id=max([a.id for a in areas] or [0]) + 1,
            load_case_id=case,
            pressure=Vector(*load["pressure"]),
            name=load.get("name"),
            panels=info["fields"],
            member_load_ids=ids,
            transfer_surface=transfer,
            span=span,
        ))

    name = load.get("name") or "LC {}".format(case)
    if info["level"] is None or not info["panels"]:
        report.append("Area load ({}): no closed fields of horizontal members found - NOT applied.".format(name))
    else:
        report.append(
            "Area load {} kN/m2, LC {}: level z = {:.3f} m{}, {} of {} fields, {:.1f} m2, "
            "{:.1f} kN on {} members ({}){}".format(
                [round(v, 3) for v in load["pressure"]], case, info["level"],
                "" if band is None else " (band {:.2f} m, slope <= {:.2f})".format(band, slope),
                info["panels_loaded"], info["panels"], info["area"], info["total"], info["members"],
                ", ".join("{} {}".format(n, rule) for rule, n in sorted(info["rules"].items())) or "-",
                "; RFEM: load transfer surfaces" if transfer else ""))
        if not info["panels_loaded"]:
            report.append("  The regions contain no field centre - check the curves (they are tested in plan).")
        if info["pruned"]:
            report.append("  {} member(s) with a free end frame no field and carry nothing.".format(info["pruned"]))
    return info


# --- a pressure over an outline -----------------------------------------------

def outline_members(model, outline, level=None, tol=1e-3, band=None, slope=None):
    """The horizontal members of a level (:func:`level_members`) whose middle lies inside the
    plan ``outline`` (a closed polygon [(x, y[, z]), ...]): ``(z, [(member, start, end), ...])``."""
    z, members = level_members(model, level=level, tol=tol, band=band, slope=slope)
    inside = []
    for member, a, b in members:
        mid = (0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1]))
        if point_in_regions(mid, [outline]):
            inside.append((member, a, b))
    return z, inside


def apply_outline_load(structural, load, to_meters=1.0, report=None):
    """One pressure over a plan ``outline``, handed to every horizontal member inside it: a floor
    plate that is not modelled and whose edges are free (no beam along them - a cantilevered
    deck), so it has no closed fields for :func:`apply_area_load`.

    ``load``: ``pressure``, ``load_case_id``, ``outline`` (one polygon [(x, y, z), ...], document
    units, scaled by ``to_meters``), ``level``, ``band``, ``slope``, ``transfer_surface``, ``name``.

    A backend that can - RFEM - carries it as one load transfer surface on the outline, its
    corners new nodes, the members inside it loaded (:class:`StructuralAreaLoad` with one panel
    ``{"outline": [[x, y, z], ...], "members": [...]}``): RFEM shares the load out. Every
    backend also gets member loads, which that surface replaces: the total spread over the
    members by length (pressure x area / their total length) - it keeps the total, not how a
    plate would share it out. Returns ``{"level", "area", "total", "members"}``.

    Plain Python 3.9: it runs inside Rhino.
    """
    from compas.geometry import Vector

    from tekton_core.core.model import StructuralAreaLoad
    from tekton_core.core.model import StructuralMemberLoad

    report = report if report is not None else []
    outline = [[c * to_meters for c in point] for point in load["outline"]]
    level = load.get("level")
    level = None if level is None else level * to_meters
    band = load.get("band")
    band = None if band is None else band * to_meters
    slope = load.get("slope")
    if band is not None and slope is None:
        slope = 0.25
    case = load.get("load_case_id", 1)
    name = load.get("name") or "LC {}".format(case)
    z, members = outline_members(structural, outline, level=level, band=band, slope=slope)
    area = abs(_signed_area(outline))
    px, py, pz = (float(v) for v in load["pressure"])
    info = {"level": z, "area": area, "total": math.sqrt(px * px + py * py + pz * pz) * area,
            "members": len(members)}
    lengths = [math.hypot(b[0] - a[0], b[1] - a[1]) for _, a, b in members]
    if not members or sum(lengths) <= 0.0:
        report.append("Outline load ({}): no horizontal members inside the outline - NOT applied.".format(name))
        return info
    per_metre = area / sum(lengths)  # m2 per m of member
    next_id = max([m.id for m in structural.member_loads] or [0]) + 1
    ids = []
    for member, _, _ in members:
        structural.member_loads.append(StructuralMemberLoad(
            id=next_id, member_id=member.id, load_case_id=case,
            force=Vector(px * per_metre, py * per_metre, pz * per_metre)))
        ids.append(next_id)
        next_id += 1
    areas = getattr(structural, "area_loads", None)
    if areas is None:
        structural.area_loads = areas = []
    if z is not None:
        outline = [[p[0], p[1], z] for p in outline]  # the surface on the members' level
    transfer = bool(load.get("transfer_surface", False))
    areas.append(StructuralAreaLoad(
        id=max([a.id for a in areas] or [0]) + 1,
        load_case_id=case,
        pressure=Vector(px, py, pz),
        name=load.get("name"),
        panels=[{"outline": outline, "members": [m.id for m, _, _ in members]}],
        member_load_ids=ids,
        transfer_surface=transfer,
    ))
    report.append("Outline load {} kN/m2, LC {}: level z = {:.3f} m, {:.1f} m2, {:.1f} kN on {} members{}".format(
        [round(v, 3) for v in (px, py, pz)], case, z, area, info["total"], len(members),
        "; RFEM: one load transfer surface" if transfer else " (spread by length)"))
    return info


# --- beam-relative ranges -----------------------------------------------------------

def element_ranges(model, member_ids):
    """Where each member lies along the element it came from: {id: (t0, t1, flipped)}.

    Relative 0..1 over the element's extent, measured along the first
    member's direction. A beam split at its joints becomes a chain of
    members; a line load given as 0.2..0.4 of the beam has to land on the
    pieces that cover that stretch, not on 0.2..0.4 of every piece.
    """
    nodes = {node.id: node.point for node in model.nodes}
    by_id = {member.id: member for member in model.members}
    chain = [by_id[i] for i in member_ids if i in by_id]
    if not chain:
        return {}
    a, b = nodes[chain[0].node_start], nodes[chain[0].node_end]
    d = [b[k] - a[k] for k in range(3)]
    length = math.sqrt(sum(c * c for c in d)) or 1.0
    d = [c / length for c in d]

    def t(p):
        return sum((p[k] - a[k]) * d[k] for k in range(3))

    spans = {}
    for member in chain:
        s, e = t(nodes[member.node_start]), t(nodes[member.node_end])
        spans[member.id] = (min(s, e), max(s, e), s > e)
    lo = min(s for s, _, _ in spans.values())
    hi = max(e for _, e, _ in spans.values())
    total = (hi - lo) or 1.0
    return {i: ((s - lo) / total, (e - lo) / total, flipped) for i, (s, e, flipped) in spans.items()}


def split_range(ranges, start, end):
    """Map an element-relative range onto its members: [(id, a, b), ...].

    `a`, `b` are relative to each member, in the member's own direction. A
    member wholly inside gets 0..1, members outside are left out.
    """
    out = []
    for member_id, (t0, t1, flipped) in ranges.items():
        lo, hi = max(start, t0), min(end, t1)
        if hi - lo <= 1e-9:
            continue
        span = (t1 - t0) or 1.0
        a, b = (lo - t0) / span, (hi - t0) / span
        if flipped:
            a, b = 1.0 - b, 1.0 - a
        a = 0.0 if a < 1e-9 else a
        b = 1.0 if b > 1.0 - 1e-9 else b
        out.append((member_id, a, b))
    return out


# --- line loads along curves ------------------------------------------------------

def line_members(model, lines, tol=0.15, band=None, slope=0.25):
    """The horizontal beam members lying along plan polylines, with how much of each the
    lines cover: ``{member_id: covered fraction}`` (0..1, of its plan length).

    A member counts when both its ends lie within ``tol`` of a segment's line in plan and
    it runs parallel to it; the columns and braces below do not pass (``slope``: rise per
    metre in plan, as :func:`level_members`). ``band``: below the highest level, the depth
    the members may lie in (None: every level).
    """
    _z, members = level_members(model, band=band if band is not None else 1e6, slope=slope)
    covered = {}
    for line in lines:
        for p, q in zip(line, line[1:]):
            length = math.hypot(q[0] - p[0], q[1] - p[1])
            if length < 1e-9:
                continue
            u = ((q[0] - p[0]) / length, (q[1] - p[1]) / length)
            for member, a, b in members:
                if any(abs((c[0] - p[0]) * u[1] - (c[1] - p[1]) * u[0]) > tol for c in (a, b)):
                    continue  # an end off the line
                ta = (a[0] - p[0]) * u[0] + (a[1] - p[1]) * u[1]
                tb = (b[0] - p[0]) * u[0] + (b[1] - p[1]) * u[1]
                span = abs(tb - ta)
                if span < 1e-9:
                    continue
                overlap = min(max(ta, tb), length) - max(min(ta, tb), 0.0)
                if overlap > 1e-9:
                    covered[member.id] = min(1.0, covered.get(member.id, 0.0) + overlap / span)
    return covered


def line_load_specs(lines, forces, load_cases, band=None):
    """The Line Load component's descriptions: a force (kN/m) and a load case per line,
    matched as :func:`area_load_specs` (a shorter list repeats its last); lines with the same
    force and load case make one description."""
    forces = [f for f in forces or [] if f is not None]
    cases = list(load_cases or []) or [None]
    if not forces:
        raise ValueError("no force")
    if not lines:
        raise ValueError("no lines")

    def pick(values, i):
        return values[min(i, len(values) - 1)]

    specs, by_key = [], {}
    for i, line in enumerate(lines):
        force = [float(v) for v in pick(forces, i)]
        case = pick(cases, i)
        key = (tuple(force), getattr(case, "id", 1))
        if key not in by_key:
            by_key[key] = {"kind": "line", "lines": [], "force": force, "load_case_id": key[1],
                           "band": None if band is None else float(band), "name": getattr(case, "name", None)}
            specs.append(by_key[key])
        by_key[key]["lines"].append(line)
    return specs


def apply_line_load(structural, load, to_meters=1.0, report=None, tol=0.15):
    """Put one line load (the Line Load component's description: ``lines``, ``force`` in kN/m,
    ``load_case_id``, ``band``) on the members lying along its lines (:func:`line_members`).

    A member the lines cover only in part gets the load scaled by that part, over its whole
    length: the total kept, as every backend takes it (RFEM's member loads here have no range).
    Returns ``{"members", "partial", "total"}``. Plain Python 3.9: it runs inside Rhino too.
    """
    from compas.geometry import Vector

    from tekton_core.core.model import StructuralMemberLoad

    report = report if report is not None else []
    lines = [[[c * to_meters for c in point] for point in line] for line in load.get("lines") or []]
    band = load.get("band")
    band = None if band is None else band * to_meters
    covered = line_members(structural, lines, tol=tol, band=band)
    nodes = {n.id: n.point for n in structural.nodes}
    by_id = {m.id: m for m in structural.members}
    fx, fy, fz = (float(v) for v in load["force"])
    next_id = max([m.id for m in structural.member_loads] or [0]) + 1
    total = 0.0
    for member_id, part in sorted(covered.items(), key=lambda kv: str(kv[0])):
        m = by_id[member_id]
        a, b = nodes[m.node_start], nodes[m.node_end]
        length = math.hypot(b[0] - a[0], b[1] - a[1])
        structural.member_loads.append(StructuralMemberLoad(
            id=next_id, member_id=member_id, load_case_id=load.get("load_case_id", 1),
            force=Vector(fx * part, fy * part, fz * part)))
        next_id += 1
        total += math.sqrt(fx * fx + fy * fy + fz * fz) * part * length
    partial = sum(1 for part in covered.values() if part < 0.99)
    length = sum(math.hypot(q[0] - p[0], q[1] - p[1]) for line in lines for p, q in zip(line, line[1:]))
    name = load.get("name") or "LC {}".format(load.get("load_case_id", 1))
    report.append("Line load {} kN/m ({}): {:.1f} m of line, {} members, {:.1f} kN{}".format(
        [round(v, 3) for v in load["force"]], name, length, len(covered), total,
        "; {} covered only in part (scaled)".format(partial) if partial else ""))
    if lines and not covered:
        report.append("  No horizontal member lies along the lines - check them (tested in plan, {} m).".format(tol))
    return {"members": len(covered), "partial": partial, "total": total}


#: A wall standing on its floor spans from it to the beam: the beam takes half; hung free, all.
WALL_SHARE = {True: 0.5, False: 1.0}


def wall_load_specs(walls, pressures, load_cases, band=None, transfer=False):
    """Wall loads' descriptions: a pressure (kN/m2, a horizontal vector) and a load case per
    wall, matched as :func:`area_load_specs` (a shorter list repeats its last); walls with the
    same pressure and load case make one description.

    ``walls``: ``{"line": [(x, y, z), ...], "floor": z, "supported": bool}`` each - the line
    along its top, at the level of the beam members it hangs on, in document units; the level
    its foot stands on; whether the floor holds the foot (else it hangs free). ``transfer``: ask
    a backend that can to carry them as load transfer surfaces (RFEM)."""
    pressures = [p for p in pressures or [] if p is not None]
    cases = list(load_cases or []) or [None]
    if not pressures:
        raise ValueError("no pressure")
    if not walls:
        raise ValueError("no walls")

    def pick(values, i):
        return values[min(i, len(values) - 1)]

    specs, by_key = [], {}
    for i, wall in enumerate(walls):
        pressure = [float(v) for v in pick(pressures, i)]
        case = pick(cases, i)
        key = (tuple(pressure), getattr(case, "id", 1))
        if key not in by_key:
            by_key[key] = {"kind": "wall", "walls": [], "pressure": pressure, "load_case_id": key[1],
                           "band": None if band is None else float(band), "transfer_surface": bool(transfer),
                           "name": getattr(case, "name", None)}
            specs.append(by_key[key])
        by_key[key]["walls"].append(dict(wall))
    return specs


def _member_runs(structural, covered, line, least=0.5):
    """The members along a line (``covered``: id -> covered fraction; those covered at least
    ``least``) as runs end to end, in order along it: ``[{"members": [...], "nodes": [...]}]``."""
    points = {n.id: n.point for n in structural.nodes}
    by_id = {m.id: m for m in structural.members}
    p, q = line[0], line[-1]
    length = math.hypot(q[0] - p[0], q[1] - p[1]) or 1.0
    u = ((q[0] - p[0]) / length, (q[1] - p[1]) / length)

    def along(node):
        c = points[node]
        return (c[0] - p[0]) * u[0] + (c[1] - p[1]) * u[1]

    items = []
    for member_id, part in covered.items():
        if part < least:
            continue
        m = by_id[member_id]
        a, b = m.node_start, m.node_end
        if along(a) > along(b):
            a, b = b, a
        items.append((along(a), member_id, a, b))
    runs = []
    for _t, member_id, a, b in sorted(items, key=lambda item: item[0]):
        if runs and runs[-1]["nodes"][-1] == a:
            runs[-1]["members"].append(member_id)
            runs[-1]["nodes"].append(b)
        else:
            runs.append({"members": [member_id], "nodes": [a, b]})
    return runs


def apply_wall_load(structural, load, to_meters=1.0, report=None, tol=0.15):
    """Put one wall load (:func:`wall_load_specs`' description) on the beam members along the
    walls' tops (:func:`line_members`): per metre the pressure times the wall's height (its
    foot to the line) times :data:`WALL_SHARE` - half standing on its floor, all hung free. A
    member covered only in part gets its part, as :func:`apply_line_load`.

    Appends the member loads (every backend takes those) and one :class:`StructuralWallLoad`
    naming them and the walls' panels (the members along each top, end to end), so a backend
    that can carry the wall itself - RFEM's load transfer surface - may do so instead.
    Returns ``{"walls", "members", "total"}``. Plain Python 3.9: it runs inside Rhino too.
    """
    from compas.geometry import Vector

    from tekton_core.core.model import StructuralMemberLoad
    from tekton_core.core.model import StructuralWallLoad

    report = report if report is not None else []
    band = load.get("band")
    band = None if band is None else band * to_meters
    pressure = [float(v) for v in load["pressure"]]
    nodes = {n.id: n.point for n in structural.nodes}
    by_id = {m.id: m for m in structural.members}
    forces, panels, total, missed = {}, [], 0.0, 0
    for wall in load.get("walls") or []:
        line = [[c * to_meters for c in point] for point in wall["line"]]
        floor = float(wall["floor"]) * to_meters
        top = sum(point[2] for point in line) / len(line)
        height = top - floor
        if height <= 1e-6:
            missed += 1
            continue
        covered = line_members(structural, [line], tol=tol, band=band)
        if not covered:
            missed += 1
            continue
        supported = bool(wall.get("supported", True))
        per_metre = height * WALL_SHARE[supported]
        for member_id, part in covered.items():
            force = forces.setdefault(member_id, [0.0, 0.0, 0.0])
            for k in range(3):
                force[k] += pressure[k] * per_metre * part
            a, b = nodes[by_id[member_id].node_start], nodes[by_id[member_id].node_end]
            total += math.sqrt(sum(v * v for v in pressure)) * per_metre * part * math.hypot(b[0] - a[0], b[1] - a[1])
        for run in _member_runs(structural, covered, line):
            panels.append(dict(run, floor=floor, supported=supported))

    case = load.get("load_case_id", 1)
    next_id = max([m.id for m in structural.member_loads] or [0]) + 1
    ids = []
    for member_id, force in sorted(forces.items(), key=lambda kv: str(kv[0])):
        structural.member_loads.append(StructuralMemberLoad(
            id=next_id, member_id=member_id, load_case_id=case, force=Vector(*force)))
        ids.append(next_id)
        next_id += 1
    if ids:
        walls = getattr(structural, "wall_loads", None)
        if walls is None:  # a model serialised before wall loads existed
            structural.wall_loads = walls = []
        walls.append(StructuralWallLoad(
            id=max([w.id for w in walls] or [0]) + 1, load_case_id=case, pressure=Vector(*pressure),
            name=load.get("name"), panels=panels, member_load_ids=ids,
            transfer_surface=bool(load.get("transfer_surface"))))
    count = len(load.get("walls") or [])
    name = load.get("name") or "LC {}".format(case)
    report.append("Wall load {} kN/m2 ({}): {} of {} walls, {} members, {:.1f} kN to the beams{}".format(
        [round(v, 3) for v in pressure], name, count - missed, count, len(forces), total,
        "; RFEM: load transfer surfaces" if load.get("transfer_surface") else ""))
    if missed:
        report.append("  {} wall(s) without a beam along their top, or no height - NOT applied.".format(missed))
    return {"walls": count - missed, "members": len(forces), "total": total}
