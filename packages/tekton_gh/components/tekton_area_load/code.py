"""Tekton Area Load - a pressure on a beam grid, in kN/m2.

For roofs and floors framed with beams and no plates: the fields between the
horizontal members of one level take the pressure, and TektonApplyLoads hands
each field's load to the members around it (45-degree rule for rectangles,
centroid rule otherwise). That has to happen after translating, because only
then do the members exist that frame each field - so this component only
describes the load, like Point and Member Load.

The regions are closed curves, tested in plan: a field is loaded when its
centre lies inside them by the even-odd rule. Outline plus inner curve is the
ring between them - a canopy around a middle field, say. Where the curves
come from is up to the definition: drawn in Rhino, or built in Grasshopper.
Without regions the whole level is loaded. On plates use Surface Load.

A shaped roof (folds, a landscape) has no single level: 'band' takes every
near-horizontal member within that depth below the highest. 'transfer' asks
RFEM to carry the load as load transfer surfaces, one per field - what an
engineer models; a field that is not planar stays member loads there.

'span' makes it one-way, "x" or "y" per region: decking or a secondary
structure that bears on two girders only. The field's load goes to the two
girders across the span and none to the others; a region that is part of a
field (a cell of an open bay) loads the nearer girder more (lever rule), over
the stretch it covers. RFEM's load transfer surfaces take the same direction.
"""
# venv: tekton-test
# r: compas, compas_timber

import os
import sys

ghenv.Component.Message = "Area Load"  # type: ignore # noqa: F821


def _repo_candidates(explicit):
    """Where to look for the monorepo, cheapest and most certain first.

    Only `isdir` calls - never a filesystem search, this runs on every solve.
    The document guess is what makes a definition stored inside the repo work
    with nothing configured at all; the cache file is what makes the path
    survive a Rhino restart. Mirrors tekton_gh.env.discover_repo_root, which
    cannot be imported yet - finding the repo is what makes it importable.
    """
    yield explicit
    yield os.environ.get("TEKTON_REPO")
    try:
        document = ghenv.Component.OnPingDocument()  # type: ignore # noqa: F821
        current = os.path.dirname(document.FilePath) if document and document.FilePath else None
        for _ in range(8):
            if not current:
                break
            yield current
            parent = os.path.dirname(current)
            current = None if parent == current else parent
    except Exception:
        pass
    try:
        with open(os.path.join(os.path.expanduser("~"), ".tekton", "repo-root")) as handle:
            yield handle.read()
    except Exception:
        pass
    for guess in ("~/Documents/GitHub/tekton", "~/Documents/git/tekton", "~/git/tekton",
                  "~/GitHub/tekton", "~/Developer/tekton", "~/src/tekton", "~/tekton",
                  "~/Documents/tekton", "~/Desktop/tekton"):
        yield guess


def _remember_repo(root):
    """Write the root down so the next Rhino session finds it by itself."""
    try:
        directory = os.path.join(os.path.expanduser("~"), ".tekton")
        if not os.path.isdir(directory):
            os.makedirs(directory)
        with open(os.path.join(directory, "repo-root"), "w") as handle:
            handle.write(root)
    except Exception:
        pass


def _setup(explicit_repo=None):
    """Make tekton_core + tekton_gh importable.

    See TektonInfo when this fails. The purge is needed because Rhino may
    already have another compas_timber loaded (the official plugin, 1.0.5),
    which knows no `compas_timber.structural`.
    """
    # Installed from the Package Manager: the `# r:` header has had Rhino
    # pip-install tekton-gh and tekton_core, there is no repo to find.
    # A repo named explicitly (input or TEKTON_REPO) still wins - that is how
    # a developer points released components at a checkout.
    if not (explicit_repo and str(explicit_repo).strip()) and not os.environ.get("TEKTON_REPO"):
        import importlib.util

        if importlib.util.find_spec("tekton_core") and importlib.util.find_spec("tekton_gh"):
            return None
    root = None
    for candidate in _repo_candidates(explicit_repo):
        candidate = str(candidate).strip() if candidate else ""
        if candidate and os.path.isdir(os.path.join(os.path.expanduser(candidate), "packages")):
            root = os.path.expanduser(candidate)
            break
    if root is None:
        raise RuntimeError(
            "Tekton repo not found. Place one component with a 'repo' input "
            "(TektonInfo, TektonTranslate, TektonBackend) on the canvas once - "
            "the path then applies for the whole session. See TektonInfo."
        )
    # Deposit it for the components without a repo input of their own.
    os.environ["TEKTON_REPO"] = root
    _remember_repo(root)
    for package in ("tekton_gh", "tekton_core"):
        src = os.path.join(root, "packages", package, "src")
        if src in sys.path:
            sys.path.remove(src)
        sys.path.insert(0, src)
    return root


def _warn(message):
    import Grasshopper

    ghenv.Component.AddRuntimeMessage(  # type: ignore # noqa: F821
        Grasshopper.Kernel.GH_RuntimeMessageLevel.Warning, message
    )


def _polygon(curve):
    """A closed curve as its corner points (document units)."""
    ok, polyline = curve.TryGetPolyline()
    if ok:
        points = list(polyline)
    else:
        # A smooth curve: fine enough to decide which field centres lie inside.
        parameters = curve.DivideByCount(128, True)
        points = [curve.PointAt(t) for t in parameters] if parameters else []
    if len(points) > 1 and points[0].DistanceTo(points[-1]) < 1e-9:
        points = points[:-1]
    return [[p.X, p.Y, p.Z] for p in points]


class _Load(object):
    """Carries the load description to TektonApplyLoads.

    A bare dict does not survive the trip: Grasshopper unpacks it into its
    keys, and a dict inside a list arrives as a .NET Dictionary. A plain
    object goes through untouched - TektonApplyLoads reads `.spec`.
    """

    def __init__(self, spec):
        self.spec = spec

    def __repr__(self):
        return "Tekton {} load, LC {}".format(self.spec.get("kind"), self.spec.get("load_case_id"))


# --------------------- INPUTS ---------------------
regions = regions  # type: ignore # noqa: F821
pressure = pressure  # type: ignore # noqa: F821
load_case = load_case  # type: ignore # noqa: F821
level: float  # type: ignore
band: float  # type: ignore
transfer: bool  # type: ignore
span = span  # type: ignore # noqa: F821


# --------------------- SCRIPT ---------------------


load = None


def _listed(value):
    """A list input as a list (an instance placed before it was a list arrives as one item)."""
    if value is None:
        return []
    return [v for v in value if v is not None] if isinstance(value, (list, tuple)) else [value]


pressures = _listed(pressure)
pressure = pressures or None
if pressure is None:
    _warn("pressure is needed - in kN/m2 as a vector, (0, 0, -3) is 3 kN/m2 downward.")
else:
    # A curve that is skipped keeps its place, so the pressures and load
    # cases stay matched to the curves they were given for.
    polygons, kept = [], []
    for index, curve in enumerate(_listed(regions)):
        if not curve.IsClosed:
            _warn("Region {} is not closed and was skipped.".format(index))
            continue
        polygon = _polygon(curve)
        if len(polygon) >= 3:
            polygons.append(polygon)
            kept.append(index)

    # Wired but empty is not "the whole level": a referenced curve that went
    # missing from the Rhino document arrives as nothing, and loading the
    # whole roof instead would be wrong without anyone noticing.
    wired = ghenv.Component.Params.Input[0].SourceCount > 0  # type: ignore # noqa: F821
    if wired and not polygons:
        _warn("'regions' is connected but no closed curve arrived (a referenced curve missing "
              "from the Rhino document?) - no load. Disconnect it to load the whole level.")
        pressure = None

if pressure is not None:
    _setup()
    from tekton_core.core.load_distribution import area_load_specs

    vectors = [(v.X, v.Y, v.Z) for v in pressures]
    cases = _listed(load_case)

    def _matched(values):
        """The values of the curves kept, by their index among the curves given."""
        return [values[min(i, len(values) - 1)] for i in kept] if values and kept else values

    try:
        spans = [str(v) for v in _listed(span)]
        specs = area_load_specs(polygons, _matched(vectors), _matched(cases), level, band, transfer,  # noqa: F821
                                _matched(spans))
    except ValueError as error:
        _warn("{}: give a closed curve per pressure, load case or span, or one of each.".format(error))
        specs = []
    for spec in specs:
        print("Area load {} kN/m2, load case {}{}, {}".format(
            [round(v, 3) for v in spec["pressure"]], spec["load_case_id"],
            ", one-way along " + spec["span"] if spec.get("span") else "",
            "{} region curve(s)".format(len(spec["regions"])) if spec["regions"] else "the whole level"))
    if specs:
        print("Fields are found and loaded by TektonApplyLoads, after translating.")
    # Handed over wrapped - see _Load. One load per pressure and load case.
    load = [_Load(spec) for spec in specs] or None
