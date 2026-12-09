"""Calling the backend worker from inside Rhino.

Why a second process at all: `dlubal-api` requires Python >= 3.10 and pulls in
grpcio, pandas and vtk. Rhino 8 runs CPython 3.9. The RFEM client therefore
cannot run in-process on principle - regardless of how we write our own code.

The process boundary is the JSON serialisation of the neutral model
(`StructuralModel.to_json` / `.from_json`). No protocol of our own, and every
run leaves behind a diffable model as a side effect - the same artefact that
is handed over to engineers.

Flow::

    Rhino                          Worker (Py 3.12)
    -----                          ----------------
    model.to_json(in.json)   -->   from_json, push, calculate, read
    from_json(out.json)      <--   model.results filled, to_json

Which worker: from a repo checkout, the repo's own ``.venv``; for a Tekton
installed from the Package Manager, the environment in ``~/.tekton/worker``
(see :func:`find_worker_python`), which `Tekton Info` sets up
(:mod:`tekton_gh.worker_setup`). ``TEKTON_WORKER_PYTHON`` overrides both.

TODO(scaffold): The worker CLI (`tekton run ...`) does not exist yet. It
belongs in `tekton_app`, which already depends on tekton_dlubal and tekton_saf
anyway. Until then `run_backend` raises a WorkerError with instructions for
doing the same step by hand.
"""

import os
import subprocess
import sys
import tempfile


class WorkerError(RuntimeError):
    """The worker did not run, or it ran and was unhappy."""


#: Overrides every other way of finding the worker interpreter.
WORKER_PYTHON_ENV_VAR = "TEKTON_WORKER_PYTHON"

#: Home of an installed Tekton outside Rhino: the worker environment lives in
#: ``worker/`` below it, and the worker runs here, so a ``.env`` in this folder
#: (``DLUBAL_API_KEY=...``) is where an installed Tekton finds the API key.
TEKTON_HOME = os.path.join(os.path.expanduser("~"), ".tekton")
WORKER_DIR = os.path.join(TEKTON_HOME, "worker")


def _venv_python(venv):
    for candidate in (
        os.path.join(venv, "bin", "python"),
        os.path.join(venv, "Scripts", "python.exe"),  # Windows
    ):
        if os.path.isfile(candidate):
            return candidate
    return None


def find_worker_python(repo_root=None):
    """The worker interpreter, or None. Never raises.

    Rhino's own interpreter will not do - it is 3.9 and has no grpc. The order
    runs from told to conventional: ``TEKTON_WORKER_PYTHON``, then the repo's
    ``.venv`` when Tekton runs from a checkout, then ``~/.tekton/worker`` for
    a Tekton installed from the Package Manager.
    """
    explicit = os.environ.get(WORKER_PYTHON_ENV_VAR, "").strip()
    if explicit:
        return explicit if os.path.isfile(explicit) else None
    if repo_root:
        found = _venv_python(os.path.join(repo_root, ".venv"))
        if found:
            return found
    return _venv_python(WORKER_DIR)


def worker_setup_hint(repo_root=None):
    """What to do when there is no worker - for messages in GH."""
    if repo_root:
        return "Run 'uv sync --extra dev' in the repo ({}).".format(repo_root)
    from tekton_gh import __version__

    return (
        "Press the 'setup' button on Tekton Info, which sets it up in the background.\n"
        "By hand (Python 3.12, needs uv):\n"
        "  uv venv --python 3.12 {dir}\n"
        "  uv pip install --python {dir} tekton-app=={v} tekton-opensees=={v}\n"
        "or point {var} at a Python that has them.".format(dir=WORKER_DIR, v=__version__, var=WORKER_PYTHON_ENV_VAR)
    )


def worker_python(repo_root=None):
    """Like :func:`find_worker_python`, but loud when there is none."""
    found = find_worker_python(repo_root)
    if found:
        return found
    explicit = os.environ.get(WORKER_PYTHON_ENV_VAR, "").strip()
    if explicit:
        raise WorkerError("{} points at {}, which does not exist.".format(WORKER_PYTHON_ENV_VAR, explicit))
    raise WorkerError("No worker environment found. " + worker_setup_hint(repo_root))


def run_backend(
    structural_model,
    repo_root,
    backend="rfem",
    load_cases=None,
    model_name="tekton-gh",
    api_key=None,
    output_path=None,
    calculate=True,
    timeout=600,
    design=False,
    mesh_size=None,
    port=None,
):
    """Send the model to a backend and (for RFEM) fetch results back.

    Parameters
    ----------
    structural_model : tekton_core.core.model.StructuralModel
    repo_root : str or None
        Root of the monorepo when Tekton runs from a checkout; the venv with
        the backend packages lives there. None for an installed Tekton.
    backend : {'rfem', 'rstab', 'saf', 'opensees'}
    load_cases : list of int, optional
        Load cases whose results are read. None = all.
    api_key : str, optional
        Never write this into the GH file - that file gets mailed around.
        Better: an environment variable the worker reads itself.
    output_path : str, optional
        Where the result model is written. None = temporary.
    calculate : bool
        When False, only push, do not calculate (the handoff case).
    design : bool
        rfem only: set up the timber design add-on and read its ratios.
    port : int, optional
        rfem/rstab: the gRPC port. None lets the client probe.
    mesh_size : float, optional
        opensees only: target edge length for plate meshing, in metres.
        A hint to the mesher, not part of the model.

    Returns
    -------
    tuple
        ``(model_with_results, log_lines)`` - the *newly loaded* model, not
        the one passed in. The results come back out of the worker process.

    Raises
    ------
    WorkerError
    """
    python = worker_python(repo_root)

    tmpdir = tempfile.mkdtemp(prefix="tekton_gh_")
    in_path = os.path.join(tmpdir, "model.json")
    out_path = output_path or os.path.join(tmpdir, "model.result.json")

    structural_model.to_json(in_path)

    command = [
        python,
        "-m",
        "tekton_app.worker",
        in_path,
        "--backend",
        backend,
        "--out",
        out_path,
        "--model-name",
        model_name,
    ]
    if load_cases:
        command += ["--load-cases", ",".join(str(int(lc)) for lc in load_cases)]
    if not calculate:
        command.append("--no-calculate")
    if design:
        command.append("--design")
    if mesh_size:
        command += ["--mesh-size", str(float(mesh_size))]
    if port:
        command += ["--port", str(int(port))]
    # Every run rebuilds the backend model from scratch - that is the contract
    # the Run component documents. Without this, the second push into the same
    # RFEM model fails on "Material No. 1 already exists".
    if backend in ("rfem", "rstab"):
        command.append("--delete-all")

    env = dict(os.environ)
    if api_key:
        env["TEKTON_API_KEY"] = api_key

    try:
        completed = subprocess.run(
            command,
            # The worker reads a .env from its working directory: the repo's
            # for a checkout, ~/.tekton/.env for an installed Tekton.
            cwd=repo_root or (TEKTON_HOME if os.path.isdir(TEKTON_HOME) else None),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
        )
    except OSError as exc:
        raise WorkerError("Worker could not be started: {}".format(exc))
    except subprocess.TimeoutExpired:
        raise WorkerError(
            "Worker timed out after {}s. RFEM is still calculating, or a modal "
            "dialog is waiting for confirmation.".format(timeout)
        )

    output = completed.stdout.decode("utf-8", "replace") if completed.stdout else ""
    log_lines = [line for line in output.splitlines() if line.strip()]

    if completed.returncode != 0:
        raise WorkerError(
            "Worker exited with code {}.\n{}".format(completed.returncode, output[-2000:])
        )

    if backend == "saf":
        return None, log_lines

    if not os.path.isfile(out_path):
        raise WorkerError("Worker reported success but wrote no result to {}".format(out_path))

    from tekton_core.core.model import StructuralModel

    return StructuralModel.from_json(out_path), log_lines


def model_fingerprint(structural_model):
    """Short hash over everything in the model that changes the answer.

    Kept here as the name the components already import; the implementation
    lives in the neutral layer (:mod:`tekton_core.core.fingerprint`), so
    the CLI and the OpenSees path get the same stamp as Grasshopper.
    """
    from tekton_core.core.fingerprint import model_fingerprint as _fingerprint

    return _fingerprint(structural_model)


def python_version_note():
    """One-liner for error messages that names the most common cause."""
    return "Rhino Python: {}. Backends need >= 3.10 and therefore run in the worker.".format(
        sys.version.split()[0]
    )
