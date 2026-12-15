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

"""Report of the observations of a built system: what each observer node subscribes and why.

Reads the exported system structure; `explain` prints the selection of one observer node, or lists
the observer nodes of the mode.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional


def structure_file(system: str, mode: Optional[str]) -> Path:
    """System structure of *mode*, the deployment's default mode without one, or the structure file named."""
    path = Path(system)
    if path.is_file():
        return path
    directory = path / "system_structure" if (path / "system_structure").is_dir() else path
    deployment = directory.parent / "deployment.json"
    if not mode and deployment.is_file():
        mode = json.loads(deployment.read_text()).get("default_mode")
    if mode:
        return directory / f"{mode}.json"
    files = sorted(directory.glob("*.json"))
    default = directory / "default.json"
    if default in files or not files:
        return default
    return files[0]


def explain(structure: Dict[str, Any], node: Optional[str]) -> List[str]:
    """Lines explaining the selection of *node*; the observer nodes of the structure without one."""
    metadata = structure.get("metadata", {})
    observations = {entry["node"]: entry for entry in metadata.get("observations", [])}
    mode = metadata.get("mode", "")
    if node is None:
        if not observations:
            return [f"Mode '{mode}' has no observer node."]
        return [f"Observer nodes of mode '{mode}':"] + [
            f"  {path} ({entry['observer_mode']}): {len(entry['topics'])} topic(s)"
            + (f" from {entry['parameter_set']}" if entry.get("parameter_set") else ", no selection")
            + (", dropped" if entry.get("dropped") else "")
            for path, entry in observations.items()
        ]
    entry = observations.get(node)
    if entry is None:
        known = ", ".join(observations) or "(none)"
        return [f"'{node}' is no observer node of mode '{mode}'. Observer nodes: {known}"]
    lines = [f"Observer node {node} ({entry['observer_mode']}), mode '{mode}'"]
    if entry.get("parameter_set"):
        lines.append(f"  selection: {entry['parameter_set']} at priority {entry['parameter_type']}")
        if entry.get("source"):
            source = entry["source"]
            line = f":{source['line']}" if "line" in source else ""
            lines.append(f"  source: {source['file_path']}{line}")
    else:
        lines.append("  selection: none")
    if entry.get("dropped"):
        lines.append("  dropped: a parameter value wins over the selection")
    lines.append(f"  topics ({len(entry['topics'])}):")
    for topic in entry["topics"]:
        lines.append(f"    {topic['topic']} [{topic['message_type']}]")
        lines.extend(f"      published by {publisher}" for publisher in topic["publishers"])
    if entry.get("parameters"):
        lines.append("  delivered parameters:")
        lines.extend(
            f"    {p['name']}: {json.dumps(p['value'])}" + (" (parameter set value)" if p.get("overridden") else "")
            for p in entry["parameters"]
        )
    for warning in entry.get("warnings", []):
        lines.append(f"  warning: {warning}")
    return lines


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="autoware-system-designer-selection",
        description="Observations of a built system",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    explain_parser = commands.add_parser("explain", help="What an observer node subscribes, and why")
    explain_parser.add_argument("system", help="Export directory of the system, or a system structure file")
    explain_parser.add_argument("node", nargs="?", help="Path of the observer node; all observer nodes without it")
    explain_parser.add_argument("--mode", help="Mode of the system (default: the default mode of the deployment)")
    args = parser.parse_args(argv)

    path = structure_file(args.system, args.mode)
    if not path.is_file():
        print(f"No system structure at {path}", file=sys.stderr)
        return 1
    lines = explain(json.loads(path.read_text()), args.node)
    print("\n".join(lines))
    return 0 if not args.node or not lines[0].startswith("'") else 1


if __name__ == "__main__":
    sys.exit(main())
