"""Mixed-integer problems solved with HiGHS in a separate process, so that a long solve can be stopped.

The same file is the child process: it reads problems from standard input and writes answers to standard output, both
pickled by this program. Nothing is written to disk. It imports only numpy and scipy, never the rest of the project.
"""
from __future__ import annotations

from collections.abc import Callable
import os
import pickle
import queue
import struct
import subprocess
import sys
import threading
import time
from typing import Any

_START = "import runpy, sys; sys.path = [p for p in sys.path if p]; runpy.run_path(sys.argv[1], run_name='__main__')"
POLL_SECONDS = 0.1
GRACE_SECONDS = 15.0       # HiGHS checks its own limit now and then; past this the process is taken to hang


def solve(problem: dict[str, Any], time_limit: float) -> dict[str, Any]:
    """Minimise ``c`` over ``lb <= x <= ub`` and ``low <= A x <= high``. Returns HiGHS's status, solution, bound and gap."""
    import numpy as np
    from scipy.optimize import Bounds, LinearConstraint, milp

    started = time.monotonic()
    rows = LinearConstraint(problem["A"], problem["low"], problem["high"]) if problem["A"].shape[0] else None
    found = milp(problem["c"], integrality=problem["integer"], bounds=Bounds(problem["lb"], problem["ub"]), constraints=rows,
                 options={"time_limit": max(0.05, float(time_limit)), "mip_rel_gap": 0.0})
    objective = None if found.x is None else float(found.fun)
    bound = getattr(found, "mip_dual_bound", None)
    if bound is None and found.status == 0:      # no integer variable is left, so the optimum is its own bound
        bound = objective
    # Every variable is bounded, so "unbounded or infeasible" can only mean infeasible.
    status = 2 if found.status == 4 and "infeasible" in str(found.message).casefold() else int(found.status)
    return {"status": status, "x": None if found.x is None else np.asarray(found.x), "objective": objective,
            "bound": None if bound is None or not np.isfinite(bound) else float(bound),
            "nodes": int(getattr(found, "mip_node_count", None) or 0), "seconds": time.monotonic() - started}


class Solver:
    """One child process for the problems of a study. ``tick`` runs between polls and may raise to stop the solve.

    A process that does not answer in time is ended and replaced, so that its late answer is never taken for that of the next problem.
    """

    def __init__(self):
        self._child: subprocess.Popen | None = None
        self._answers: queue.Queue = queue.Queue()

    def __enter__(self) -> "Solver":
        self._start()
        return self

    def __exit__(self, *_) -> None:
        self._stop()

    def _start(self) -> None:
        flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        try:
            self._child = subprocess.Popen([sys.executable, "-c", _START, os.path.abspath(__file__)], stdin=subprocess.PIPE,
                                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **flags)
        except OSError:            # no child processes here: solve in this one, where a solve ends only at its time limit
            return
        self._answers = queue.Queue()
        threading.Thread(target=self._listen, args=(self._child.stdout, self._answers), daemon=True).start()

    def _stop(self) -> None:
        if self._child is not None:
            self._child.kill()
            self._child.wait()
            for pipe in (self._child.stdin, self._child.stdout):
                try:
                    pipe.close()
                except OSError:
                    pass
            self._child = None

    @staticmethod
    def _listen(stream, answers: queue.Queue) -> None:
        try:
            while (answer := _read(stream)) is not None:
                answers.put(answer)
        except (OSError, ValueError, EOFError, pickle.UnpicklingError):      # the process ended in the middle of an answer
            pass
        answers.put(None)

    def __call__(self, problem: dict[str, Any], time_limit: float, tick: Callable[[float], None] = lambda seconds: None) -> dict[str, Any]:
        if self._child is None:
            tick(0.0)
            return solve(problem, time_limit)
        answer, asked, spent, seen = None, True, 0.0, time.monotonic()
        try:
            _write(self._child.stdin, (problem, time_limit))
        except OSError:                # the process is gone
            asked = False
        while asked and spent < time_limit + GRACE_SECONDS:
            tick(spent)
            try:
                answer, asked = self._answers.get(timeout=POLL_SECONDS), False
            except queue.Empty:
                pass
            now = time.monotonic()
            spent, seen = spent + min(now - seen, 1.0), now          # the hours that a laptop slept are not solving time
        if answer is None:
            self._stop()
            self._start()
            return {"status": -1, "x": None, "objective": None, "bound": None, "nodes": 0, "seconds": spent}
        return {**answer, "seconds": min(answer["seconds"], spent)}


def _write(stream, value: Any) -> None:
    data = pickle.dumps(value, protocol=pickle.HIGHEST_PROTOCOL)
    stream.write(struct.pack("<Q", len(data)) + data)
    stream.flush()


def _read(stream) -> Any:
    size = stream.read(8)
    return pickle.loads(stream.read(struct.unpack("<Q", size)[0])) if len(size) == 8 else None


def _serve() -> None:
    answers = os.fdopen(os.dup(1), "wb")
    os.dup2(os.open(os.devnull, os.O_WRONLY), 1)       # HiGHS may print; that must not reach the answers
    while (asked := _read(sys.stdin.buffer)) is not None:
        try:
            answer = solve(*asked)
        except Exception:                              # reported as a failed solve; the text could hold input values
            answer = {"status": -1, "x": None, "objective": None, "bound": None, "nodes": 0, "seconds": 0.0}
        _write(answers, answer)


if __name__ == "__main__":
    _serve()
