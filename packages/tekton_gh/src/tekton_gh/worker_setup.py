"""Setting up the worker environment of an installed Tekton, from inside Rhino.

The backends need Python >= 3.11 (dlubal-api) and run in a worker process
(see :mod:`tekton_gh.worker`). From a repo checkout that is the repo's own
``.venv``. A Tekton installed from the Package Manager has no repo, so the
worker lives in ``~/.tekton/worker``, and this module creates it:

1. ``uv venv --python 3.12`` - uv fetches that Python itself if the machine
   has none. uv comes with tekton-gh as a dependency, so Rhino's package
   installer has already put it next to the components.
2. ``uv pip install tekton-app==X tekton-opensees==X``, the version of the
   installed components.
3. A smoke import of the backends, then a marker file with the version.

All of it happens in a staging folder (``worker.new``) that replaces the old
worker only once everything succeeded, so a failed update leaves a working
worker behind. It runs on a background thread - a first install downloads a
Python and several hundred MB of packages, and Grasshopper must not freeze
for that long. Progress goes to ``~/.tekton/worker-setup.log`` and
``~/.tekton/worker-setup.json``; `Tekton Info` reads both on every solve.

Rhino 8 runs CPython 3.9: no PEP 604 unions, no match statements here.
"""

import datetime
import json
import os
import shutil
import subprocess
import threading

from tekton_gh.worker import TEKTON_HOME
from tekton_gh.worker import WORKER_DIR
from tekton_gh.worker import _venv_python

#: The worker's Python. dlubal-api needs >= 3.11; 3.12 is what CI tests.
WORKER_PYTHON_VERSION = "3.12"

#: A uv binary to use instead of searching for one.
UV_ENV_VAR = "TEKTON_UV"

#: Extra package location (a folder of wheels) for testing unreleased builds:
#: passed to uv as --find-links.
FIND_LINKS_ENV_VAR = "TEKTON_WORKER_FIND_LINKS"

STATE_FILE = os.path.join(TEKTON_HOME, "worker-setup.json")
LOG_FILE = os.path.join(TEKTON_HOME, "worker-setup.log")

#: Written into the worker folder once it works; holds the Tekton version.
MARKER_NAME = "tekton-worker.json"

THREAD_NAME = "tekton-worker-setup"

#: Imported by the smoke test: everything the worker CLI loads for a run.
SMOKE_IMPORTS = "import tekton_core, tekton_saf, tekton_dlubal, tekton_opensees, tekton_app.worker"

# Rhino's embedded Python may set these; they would point the 3.12
# interpreter (and uv) at Rhino's 3.9 standard library and packages.
_ENV_DROP = ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV", "PYTHONEXECUTABLE", "CONDA_PREFIX")


def _now():
    return datetime.datetime.now().replace(microsecond=0).isoformat()


def _is_file(path):
    return bool(path) and os.path.isfile(path)


def _uv_next_to_package():
    """The uv binary that came with the ``uv`` package from PyPI, or None.

    ``uv.find_uv_bin`` knows the regular install layouts; Rhino installs
    packages with ``pip --target``, which puts the binary in ``bin/`` (or
    ``Scripts/``) beside the package folder - checked as well.
    """
    try:
        import uv
    except ImportError:
        return None
    try:
        found = uv.find_uv_bin()
        if _is_file(found):
            return found
    except Exception:
        pass
    site = os.path.dirname(os.path.dirname(os.path.abspath(uv.__file__)))
    for candidate in (
        os.path.join(site, "bin", "uv"),
        os.path.join(site, "Scripts", "uv.exe"),
        os.path.join(site, "bin", "uv.exe"),
    ):
        if _is_file(candidate):
            return candidate
    return None


def _uv_in_usual_places():
    """uv installed by its own installer or Homebrew.

    Rhino started from the Dock or the Start menu does not get the shell's
    PATH, so `shutil.which` alone misses these.
    """
    home = os.path.expanduser("~")
    candidates = [
        os.path.join(home, ".local", "bin", "uv"),
        os.path.join(home, ".cargo", "bin", "uv"),
        os.path.join(home, ".local", "bin", "uv.exe"),
        os.path.join(home, ".cargo", "bin", "uv.exe"),
        "/opt/homebrew/bin/uv",
        "/usr/local/bin/uv",
    ]
    for candidate in candidates:
        if _is_file(candidate):
            return candidate
    return None


def find_uv():
    """The uv binary to set the worker up with, or None. Never raises.

    ``TEKTON_UV`` first, then the uv that came with tekton-gh, then one on
    PATH or in the usual install folders.
    """
    explicit = os.environ.get(UV_ENV_VAR, "").strip()
    if explicit:
        return explicit if _is_file(explicit) else None
    return _uv_next_to_package() or shutil.which("uv") or _uv_in_usual_places()


def worker_requirements(version):
    """The packages the worker needs, pinned to the components' version."""
    return ["tekton-app=={}".format(version), "tekton-opensees=={}".format(version)]


def venv_python_path(venv):
    """Where `uv venv` puts the interpreter - before it exists."""
    if os.name == "nt":
        return os.path.join(venv, "Scripts", "python.exe")
    return os.path.join(venv, "bin", "python")


def setup_commands(uv, version, venv, find_links=None):
    """The commands that build a worker in ``venv``, in order."""
    python = venv_python_path(venv)
    install = [uv, "pip", "install", "--python", python] + worker_requirements(version)
    if find_links:
        install += ["--find-links", find_links]
    return [
        # --relocatable: the venv is built as worker.new and renamed at the end.
        [uv, "venv", "--relocatable", "--python", WORKER_PYTHON_VERSION, venv],
        install,
        [python, "-c", SMOKE_IMPORTS],
    ]


def subprocess_env():
    """The environment for uv and the new interpreter: Rhino's Python left out."""
    env = dict(os.environ)
    for name in _ENV_DROP:
        env.pop(name, None)
    return env


def installed_version(worker_dir=WORKER_DIR):
    """The Tekton version the worker was set up for, or None.

    None also for a worker made by hand (no marker) - it may well work, but
    nobody can tell which version it carries.
    """
    try:
        with open(os.path.join(worker_dir, MARKER_NAME), encoding="utf-8") as handle:
            return json.load(handle).get("version")
    except Exception:
        return None


def _read_state(state_file):
    try:
        with open(state_file, encoding="utf-8") as handle:
            return json.load(handle)
    except Exception:
        return {}


def _write_state(state_file, **state):
    try:
        directory = os.path.dirname(state_file)
        if directory and not os.path.isdir(directory):
            os.makedirs(directory)
        with open(state_file, "w", encoding="utf-8") as handle:
            json.dump(state, handle, indent=2)
    except Exception:
        pass


def is_running():
    """Is a setup thread alive in this Rhino session?

    Looked up by thread name rather than kept in a module variable: the
    components reload tekton_gh modules, and a reload must not lose track of a
    setup that is still downloading.
    """
    return any(thread.name == THREAD_NAME and thread.is_alive() for thread in threading.enumerate())


def status(version, worker_dir=WORKER_DIR, state_file=STATE_FILE):
    """Where the worker stands, as a dict with at least ``state``.

    ``state`` is one of:

    - ``running`` - a setup is under way in this session.
    - ``failed`` - the last setup failed (``error``); the old worker, if any, is untouched.
    - ``interrupted`` - a setup was running when Rhino closed.
    - ``ready`` - a worker set up for ``version``.
    - ``outdated`` - a worker for another version (``installed``).
    - ``unknown`` - a worker without a marker (made by hand).
    - ``missing`` - no worker.
    """
    record = _read_state(state_file)
    if is_running():
        return dict(record, state="running")
    if record.get("state") == "running":
        return dict(record, state="interrupted")

    python = _venv_python(worker_dir)
    installed = installed_version(worker_dir)
    if record.get("state") == "failed" and installed != version:
        return dict(record, state="failed", python=python, installed=installed)
    if not python:
        return {"state": "missing"}
    if installed is None:
        return {"state": "unknown", "python": python}
    if installed != version:
        return {"state": "outdated", "python": python, "installed": installed}
    return {"state": "ready", "python": python, "installed": installed}


def _remove(path):
    if os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)


def run_setup(version, uv, worker_dir=WORKER_DIR, log_file=LOG_FILE, find_links=None, runner=None):
    """Build the worker for ``version`` and put it in place. Synchronous.

    Raises RuntimeError with the reason when a step fails; the staging folder
    is removed and an existing worker stays as it was.

    ``runner(command, log)`` runs one command and returns its exit code; the
    default runs it as a subprocess and writes its output into ``log``.
    """
    runner = runner or _run_logged
    staging = worker_dir + ".new"
    retired = worker_dir + ".old"
    _remove(staging)

    log_dir = os.path.dirname(log_file)
    if log_dir and not os.path.isdir(log_dir):
        os.makedirs(log_dir)
    with open(log_file, "w", encoding="utf-8") as log:
        log.write("Tekton {} worker setup, {}\nuv: {}\n".format(version, _now(), uv))
        try:
            for command in setup_commands(uv, version, staging, find_links):
                log.write("\n$ {}\n".format(" ".join(command)))
                log.flush()
                code = runner(command, log)
                if code != 0:
                    raise RuntimeError("'{}' exited with code {}".format(" ".join(command[:3]), code))

            with open(os.path.join(staging, MARKER_NAME), "w", encoding="utf-8") as handle:
                json.dump({"version": version, "python": WORKER_PYTHON_VERSION, "created": _now()}, handle, indent=2)

            # Swap only now: up to here a failure left the old worker alone.
            _remove(retired)
            if os.path.isdir(worker_dir):
                os.rename(worker_dir, retired)
            os.rename(staging, worker_dir)
            _remove(retired)
            log.write("\nWorker ready: {}\n".format(worker_dir))
        except Exception as exc:
            _remove(staging)
            log.write("\nFAILED: {}\n".format(exc))
            raise


def _run_logged(command, log):
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW: no console flashing up
    try:
        completed = subprocess.run(
            command, stdout=log, stderr=subprocess.STDOUT, env=subprocess_env(), cwd=os.path.expanduser("~"), **kwargs
        )
    except OSError as exc:
        log.write("{}\n".format(exc))
        return 127
    return completed.returncode


def start(version, worker_dir=WORKER_DIR, state_file=STATE_FILE, log_file=LOG_FILE):
    """Start setting the worker up in the background, if it needs it.

    Returns a short sentence about what happened. Does nothing while a setup
    runs or when the worker already matches ``version``, so a Toggle left on
    does not reinstall on every solve.
    """
    current = status(version, worker_dir, state_file)
    if current["state"] == "running":
        return "Worker setup is already running."
    if current["state"] == "ready":
        return "Worker is already set up for Tekton {}.".format(version)

    uv = find_uv()
    if not uv:
        return (
            "uv not found - it normally comes with tekton-gh. Install it "
            "(https://docs.astral.sh/uv/) or point {} at the uv binary.".format(UV_ENV_VAR)
        )
    find_links = os.environ.get(FIND_LINKS_ENV_VAR, "").strip() or None

    _write_state(state_file, state="running", version=version, started=_now(), log=log_file, pid=os.getpid())

    def work():
        try:
            run_setup(version, uv, worker_dir, log_file, find_links)
        except Exception as exc:
            _write_state(state_file, state="failed", version=version, finished=_now(), error=str(exc), log=log_file)
        else:
            _write_state(state_file, state="done", version=version, finished=_now(), log=log_file)

    thread = threading.Thread(target=work, name=THREAD_NAME)
    thread.daemon = True
    thread.start()
    return "Worker setup started (Tekton {}).".format(version)


def log_tail(lines=8, log_file=LOG_FILE):
    """The last lines of the setup log, for the report."""
    try:
        with open(log_file, encoding="utf-8", errors="replace") as handle:
            content = [line.rstrip() for line in handle if line.strip()]
    except Exception:
        return []
    return content[-lines:]


def report_lines(version, worker_dir=WORKER_DIR, state_file=STATE_FILE, log_file=LOG_FILE):
    """What `Tekton Info` prints about the worker."""
    current = status(version, worker_dir, state_file)
    state = current["state"]
    press = "press the 'setup' button on Tekton Info"
    if state == "ready":
        return ["Worker: OK (Tekton {}) {}".format(version, current["python"])]
    if state == "running":
        lines = [
            "Worker: SETTING UP since {} - recompute (F5) to refresh.".format(current.get("started", "?")),
            "  First install downloads Python {} and the backends; a few minutes.".format(WORKER_PYTHON_VERSION),
            "  Log: {}".format(log_file),
        ]
        return lines + ["  | " + line for line in log_tail(3, log_file)]
    if state == "failed":
        lines = ["Worker: SETUP FAILED - {}".format(current.get("error", "see log")), "  Log: {}".format(log_file)]
        lines += ["  | " + line for line in log_tail(8, log_file)]
        if current.get("python"):
            lines.append("  The previous worker is still in place ({}).".format(current["python"]))
        return lines + ["  -> Fix the cause, then {} again.".format(press)]
    if state == "interrupted":
        return ["Worker: setup was interrupted (Rhino closed?) -> {} again.".format(press)]
    if state == "outdated":
        return [
            "Worker: set up for Tekton {}, the components are {}.".format(current["installed"], version),
            "  -> {} to update it.".format(press.capitalize()),
        ]
    if state == "unknown":
        return ["Worker: {} (made by hand, version unknown)".format(current["python"])]
    return [
        "Worker: NOT SET UP",
        "  -> {}: installs Python {} and the backends into".format(press.capitalize(), WORKER_PYTHON_VERSION),
        "     {} (a few minutes; Grasshopper stays usable).".format(worker_dir),
    ]
