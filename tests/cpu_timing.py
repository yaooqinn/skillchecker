"""CPU time of two sizes of one piece of work, for the tests that check that a step takes time
linear in its input: the larger size done once against the smaller done as many times as it is
smaller is the same work when the time is linear.

The tests that time a step that could run for minutes run it in a subprocess with a timeout
(`ratio_in_subprocess`); the subprocess puts this folder first on `sys.path` to import this."""
import json
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

HERE = Path(__file__).resolve().parent


def clock_step() -> float:
    """The step `time.process_time()` moves in here. `time.get_clock_info()` does not say: on
    Windows it reports 1e-07, the unit of GetProcessTimes, while the clock moves in steps of
    15.6 ms."""
    steps = []
    for _ in range(5):
        start = time.process_time()
        while (now := time.process_time()) == start:
            pass
        steps.append(now - start)
    return max(steps)


def cpu_ratio(big: Callable[[], object], small: Callable[[], object]) -> tuple[float, float]:
    """The CPU seconds of a call of `big` over those of a call of `small`, and the clock step.

    Each sample repeats its call until it spans 20 ms of CPU time, or 50 steps of the clock
    where a step is longer, so a step of the clock or a short stall moves it little. The two
    take turns five times, so a slow stretch of the machine slows both, and the fastest sample
    of each counts."""
    tick = clock_step()
    window = max(50 * tick, 0.02)

    def sample(work: Callable[[], object]) -> float:
        runs, start = 0, time.process_time()
        while (seconds := time.process_time() - start) < window or not runs:
            work()
            runs += 1
        return seconds / runs

    big_best = small_best = float("inf")
    for _ in range(5):
        big_best = min(big_best, sample(big))
        small_best = min(small_best, sample(small))
    return big_best / small_best, tick


def ratio_in_subprocess(code: str) -> tuple[float, float]:
    """The result of `cpu_ratio` that `code` prints as JSON, run by a new interpreter with
    this folder in `sys.argv[1]`. Its timeout of 10 minutes turns a step that would take
    longer into a failure."""
    proc = subprocess.run([sys.executable, "-c", code, str(HERE)], capture_output=True,
                          text=True, timeout=600)
    assert proc.returncode == 0, proc.stderr
    ratio, tick = json.loads(proc.stdout)
    return ratio, tick
