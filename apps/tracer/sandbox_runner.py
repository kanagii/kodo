# apps/tracer/sandbox_runner.py
"""
Child process for sandbox.run_isolated(). Not a Django module: it is started
as `python -I sandbox_runner.py` with an empty environment, reads
{"source", "data_structure", "driver"} as JSON on stdin, runs the trace engine
and writes {"steps", "error"} as JSON on stdout.

Limits are set here, before any student code runs (Linux only; the resource
module doesn't exist on Windows, where the parent's kill timeout still applies).
"""

import json
import os
import sys

MEMORY_LIMIT = 512 * 1024 * 1024  # bytes of address space for this process
CPU_SECONDS = 8                   # CPU time before the kernel kills it
MAX_RESULT_BYTES = 8 * 1024 * 1024


def _limit_resources():
    try:
        import resource
    except ImportError:
        return
    for name, value in (
        ("RLIMIT_AS", MEMORY_LIMIT),
        ("RLIMIT_CPU", CPU_SECONDS),
        ("RLIMIT_FSIZE", 0),   # may not write files
        ("RLIMIT_NPROC", 0),   # may not start processes
        ("RLIMIT_CORE", 0),
    ):
        limit = getattr(resource, name, None)
        if limit is None:
            continue
        try:
            resource.setrlimit(limit, (value, value))
        except (ValueError, OSError):
            pass  # best effort: some hosts don't allow every limit


def main():
    request = json.loads(sys.stdin.read())
    _limit_resources()
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import engine  # stdlib only, no Django

    steps, error = engine.run_traced_code(
        request["source"], request.get("data_structure", ""), request.get("driver"),
    )
    try:
        result = json.dumps({"steps": steps, "error": error})
    except MemoryError:
        result = None
    if result is None or len(result) > MAX_RESULT_BYTES:
        steps = None  # free the big trace before building the small reply
        result = json.dumps({
            "steps": [],
            "error": "The trace got too big to save (very large variables?).",
        })
    sys.stdout.write(result)


if __name__ == "__main__":
    main()
