"""Tekton Line Load - a line load along curves, in kN/m.

A hung facade, a parapet, a wall standing on a beam grid: the load runs along a
line, and TektonApplyLoads puts it on the horizontal members lying along it (in
plan, within 0.15 m) - not on the columns or legs below, whose plan may lie on
the same line. A member the line covers only in part takes its share over its
whole length, so the total is kept on every backend.

A force and a load case per curve (a shorter list repeats its last): loads
computed elsewhere, line by line - the facade's, from its height.
"""
# venv: tekton-test
# r: compas, compas_timber

import os
import sys

ghenv.Component.Message = "Line Load"  # type: ignore # noqa: F821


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


def _points(curve):
    """A curve as its plan polyline (document units)."""
    ok, polyline = curve.TryGetPolyline()
    if ok:
        return [[p.X, p.Y, p.Z] for p in polyline]
    parameters = curve.DivideByCount(64, True)
    return [[p.X, p.Y, p.Z] for p in (curve.PointAt(t) for t in parameters)] if parameters else []


class _Load(object):
    """Carries the load description to TektonApplyLoads (see Area Load)."""

    def __init__(self, spec):
        self.spec = spec

    def __repr__(self):
        return "Tekton line load, LC {}".format(self.spec.get("load_case_id"))


def _listed(value):
    if value is None:
        return []
    return [v for v in value if v is not None] if isinstance(value, (list, tuple)) else [value]


# --------------------- INPUTS ---------------------
lines = lines  # type: ignore # noqa: F821
force = force  # type: ignore # noqa: F821
load_case = load_case  # type: ignore # noqa: F821
band: float  # type: ignore


# --------------------- SCRIPT ---------------------

load = None
curves = [_points(c) for c in _listed(lines)]
curves = [c for c in curves if len(c) >= 2]
forces = [(v.X, v.Y, v.Z) for v in _listed(force)]
if not curves or not forces:
    _warn("lines and force are both needed - force in kN/m as a vector, (0, 0, -3) is 3 kN/m downward.")
else:
    _setup()
    from tekton_core.core.load_distribution import line_load_specs

    try:
        specs = line_load_specs(curves, forces, _listed(load_case), band)
    except ValueError as error:
        _warn("{}: give a force per line, or one for all.".format(error))
        specs = []
    for spec in specs:
        print("Line load {} kN/m, load case {}, {} line(s)".format(
            [round(v, 3) for v in spec["force"]], spec["load_case_id"], len(spec["lines"])))
    load = [_Load(spec) for spec in specs] or None
