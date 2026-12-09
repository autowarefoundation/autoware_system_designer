# Copyright 2026 TIER IV, inc.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Analysis of a closed measurement window in a process of its own, so a launch ends without waiting for it.

The runtime writes the inputs of ``analyze_traces`` to ``analysis.pickle`` in the trace directory
and starts this module on that directory, in a session of its own. The process logs to
``analysis.log`` and keeps ``analysis.json``, the state of the analysis: ``analyzing`` with its
pid, then ``done`` with the latency file or ``failed`` with the error, each with a message.
"""

from __future__ import annotations

import json
import logging
import os
import pickle
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Optional

INPUT_FILE = "analysis.pickle"
STATUS_FILE = "analysis.json"
LOG_FILE = "analysis.log"

logger = logging.getLogger(__name__)


def write_status(trace_dir: Path, status: dict[str, Any]) -> None:
    path = Path(trace_dir) / STATUS_FILE
    partial = path.with_suffix(".json.partial")
    partial.write_text(json.dumps(status))
    os.replace(partial, path)


def read_status(path: Path) -> Optional[dict[str, Any]]:
    try:
        status = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None
    return status if isinstance(status, dict) else None


def start(trace_dir: Path, inputs: dict[str, Any]) -> subprocess.Popen:
    """Starts the analysis of ``inputs`` (keyword arguments of ``analyze_traces``) in a process of its own."""
    trace_dir = Path(trace_dir)
    with open(trace_dir / INPUT_FILE, "wb") as handle:
        pickle.dump(inputs, handle)
    write_status(trace_dir, {"state": "analyzing", "started_at": time.time(), "message": "analysis starting"})
    env = {k: v for k, v in os.environ.items() if k != "LD_PRELOAD"}
    with open(trace_dir / LOG_FILE, "ab") as log:
        return subprocess.Popen(
            [sys.executable, "-m", __name__, str(trace_dir)],
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            env=env,
            start_new_session=True,
        )


def main(argv: Optional[list[str]] = None) -> int:
    from .session import analyze_traces, describe_result

    args = sys.argv[1:] if argv is None else argv
    trace_dir = Path(args[0])
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    begin = time.time()
    status: dict[str, Any] = {"state": "analyzing", "pid": os.getpid(), "started_at": begin}
    write_status(trace_dir, {**status, "message": "analyzing"})
    try:
        with open(trace_dir / INPUT_FILE, "rb") as handle:
            inputs = pickle.load(handle)
        result = analyze_traces(**inputs)
    except Exception as exc:  # noqa: BLE001
        logger.exception("measure: analysis failed")
        message = f"analysis failed: {exc}; traces kept in {trace_dir}"
        write_status(trace_dir, {**status, "state": "failed", "finished_at": time.time(), "message": message})
        return 1
    message = describe_result(result, inputs["latency_out"], time.time() - begin)
    logger.info("measure: %s", message)
    write_status(
        trace_dir,
        {
            **status,
            "state": "done",
            "finished_at": time.time(),
            "message": message,
            "latency_out": str(inputs["latency_out"]),
        },
    )
    try:
        (trace_dir / INPUT_FILE).unlink()
    except OSError:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
