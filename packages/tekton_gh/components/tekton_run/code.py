"""Tekton Run - model to the backend, calculate, results back.

Runs in a **process of its own**: `dlubal-api` requires Python >= 3.10 and
pulls in grpcio/pandas/vtk, Rhino runs 3.9. The process boundary is the JSON
serialisation of the neutral model - no protocol of our own, and every run
leaves behind a handover-ready model as a side effect.

Trigger by button ONLY. Two reasons: the run blocks Grasshopper for as long as
it calculates, and every run rebuilds the model in the backend from scratch. An
auto-recompute on every slider wiggle would be fatal.

RFEM/RSTAB: every call counts against the Dlubal API plan (Free: 500 a month).
A push is about 15 requests; calculating and reading the results back adds 5
per load case or combination - most of a run. 'calculate' False pushes only;
calculating and looking at results in RFEM itself costs nothing. The footer shows
the run's cost with the current input ("~81 API req."), before the button is
pressed; with OpenSees or SAF none.
"""
# venv: tekton-test
# r: compas, compas_timber

import os
import sys
import time

ghenv.Component.Message = "Run"  # type: ignore # noqa: F821

# --------------------- INPUTS ---------------------
structural = structural  # type: ignore # noqa: F821
backend = backend  # type: ignore # noqa: F821
load_cases = load_cases  # type: ignore # noqa: F821
model_name: str  # type: ignore
calculate: bool  # type: ignore
run: bool  # type: ignore

# --------------------- SCRIPT ---------------------

log = []
stamp = None

# Results survive a solve without the button: otherwise every canvas update
# would lose data. sticky keeps them on the component instance.
import scriptcontext as sc  # noqa: E402

_key = "tekton_run_{}".format(ghenv.Component.InstanceGuid)  # type: ignore # noqa: F821
_cached = sc.sticky.get(_key)


def _warn(message):
    import Grasshopper

    ghenv.Component.AddRuntimeMessage(  # type: ignore # noqa: F821
        Grasshopper.Kernel.GH_RuntimeMessageLevel.Warning, message
    )


def _error(message):
    import Grasshopper

    ghenv.Component.AddRuntimeMessage(  # type: ignore # noqa: F821
        Grasshopper.Kernel.GH_RuntimeMessageLevel.Error, message
    )


def _api_footer():
    """RFEM/RSTAB: about how many Dlubal API requests a run with this input costs,
    for the footer; None for a backend that makes no API calls."""
    if structural is None or backend is None:
        return None
    get = backend.get if isinstance(backend, dict) else lambda k, d=None: getattr(backend, k, d)
    gh_src = os.path.join(get("repo") or "", "packages", "tekton_gh", "src")
    if os.path.isdir(gh_src) and gh_src not in sys.path:
        sys.path.insert(0, gh_src)
    try:
        import importlib

        import tekton_gh.worker as worker

        if not hasattr(worker, "api_request_footer"):  # Rhino still holds a worker from before
            worker = importlib.reload(worker)
        api_request_footer = worker.api_request_footer
    except (ImportError, AttributeError):
        return None
    return api_request_footer(structural, get("backend", "rfem"), list(load_cases) if load_cases else None,
                              True if calculate is None else bool(calculate))  # noqa: F821


_api = _api_footer()

if not run:
    if _cached:
        structural, log, stamp = _cached["model"], _cached["log"], _cached["stamp"]
        ghenv.Component.Message = "Run\n({})".format(_cached["stamp"])  # type: ignore # noqa: F821
        _warn("Cached result from {}. Press the button for a new run.".format(_cached["stamp"]))
    else:
        log = ["Ready. Set 'run' to True to calculate."]

elif structural is None or backend is None:
    _error("structural and backend are both needed.")

else:
    def _cfg(key, default=None):
        if isinstance(backend, dict):
            return backend.get(key, default)
        return getattr(backend, key, default)

    repo = _cfg("repo")
    kind = _cfg("backend", "rfem")
    api_key = _cfg("api_key")
    filepath = _cfg("filepath")

    gh_src = os.path.join(repo or "", "packages", "tekton_gh", "src")
    if os.path.isdir(gh_src) and gh_src not in sys.path:
        sys.path.insert(0, gh_src)

    # Rhino keeps imported modules for the life of the process. Reload on
    # every run, so an edit to tekton_gh/worker.py in the repo takes effect
    # without restarting Rhino. Cheap: this only runs behind the button.
    import importlib
    import tekton_gh.worker
    importlib.reload(tekton_gh.worker)
    from tekton_gh.worker import WorkerError, model_fingerprint, run_backend

    fingerprint = model_fingerprint(structural)
    started = time.time()
    ghenv.Component.Message = "calculating..."  # type: ignore # noqa: F821

    try:
        result_model, worker_log = run_backend(
            structural,
            repo_root=repo,
            backend=kind or "rfem",
            load_cases=list(load_cases) if load_cases else None,
            model_name=model_name or "tekton-gh",
            api_key=api_key,
            calculate=True if calculate is None else bool(calculate),
            design=bool(_cfg("design", False)) and kind == "rfem",
            port=_cfg("port", None) if kind in ("rfem", "rstab") else None,
            # Plate mesh density, opensees only. It changes how long a run
            # takes and how close it is to converged - see meshing.py.
            mesh_size=_cfg("mesh_size", None) if kind == "opensees" else None,
            # The backend's filepath is the SAF target - without it the xlsx
            # lands in the temp folder. For rfem/rstab the result model goes
            # to a temp file the component reads back; a SAF path left over
            # from another backend must not become the result path.
            output_path=filepath if kind == "saf" else None,
        )
    except WorkerError as exc:
        _error(str(exc))
        log = str(exc).splitlines()
        ghenv.Component.Message = "Error"  # type: ignore # noqa: F821
    else:
        elapsed = time.time() - started
        log = list(worker_log) + ["Duration: {:.1f}s".format(elapsed)]

        if result_model is not None:
            structural = result_model
            # Write the fingerprint of the *sent* model into every result set.
            # That lets TektonResults compare later whether the canvas now shows
            # a different model than the one calculated - results that silently
            # survive a design change are the most dangerous failure mode of
            # this workflow.
            for result_set in (getattr(structural, "results", {}) or {}).values():
                metadata = getattr(result_set, "metadata", None)
                if metadata is None:
                    result_set.metadata = metadata = {}
                metadata["model_fingerprint"] = fingerprint
                metadata["calculated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")

        stamp = "{} @ {}".format(fingerprint, time.strftime("%H:%M:%S"))
        ghenv.Component.Message = "Run\n({})".format(stamp)  # type: ignore # noqa: F821
        sc.sticky[_key] = {"model": structural, "log": log, "stamp": stamp}

        total_results = len(getattr(structural, "results", {}) or {})
        if total_results == 0:
            _warn(
                "Calculation triggered, but no results came back. The worker "
                "log below names the reason - usually a result table that RFEM "
                "does not deliver."
            )

for line in log:
    print(line)

# The run's cost in the footer, under whatever the run left there (RFEM/RSTAB only).
if _api:
    ghenv.Component.Message = "{}\n{}".format(ghenv.Component.Message, _api)  # type: ignore # noqa: F821
