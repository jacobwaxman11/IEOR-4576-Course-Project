"""Per-job core limits on a DGX Spark node.

A job here is one command: a replication run, an extension experiment or the cost model.
Each one runs at most :data:`MAX_CORES` shard workers or fit threads.  Eight busy cores per
job ran the nodes at 94-97 C, so the cap is 6; the Makefile's default is ``WORKERS=4``.
"""

from __future__ import annotations

#: At most this many shard workers, or random-forest fit threads, for one job.
MAX_CORES = 6


def cap_workers(requested: int, what: str = "workers") -> int:
    """``requested`` clamped to ``1..MAX_CORES``, with a note when it had to change."""
    workers = max(1, min(int(requested), MAX_CORES))
    if workers != int(requested):
        print(f"note: {requested} {what} requested; the node cap is {MAX_CORES}, "
              f"using {workers}")
    return workers
