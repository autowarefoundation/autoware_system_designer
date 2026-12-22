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

import argparse
import logging
import os
import subprocess
import sys
import tempfile
from functools import lru_cache, partial
from pathlib import Path
from typing import List, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
PACKAGE_ROOT = SCRIPT_DIR.parent
if str(PACKAGE_ROOT) not in sys.path:
    sys.path.insert(0, str(PACKAGE_ROOT))


from autoware_system_designer.common.exceptions import NodeConfigurationError, ValidationError  # noqa: E402
from autoware_system_designer.common.logging_utils import (  # noqa: E402
    configure_split_stream_logging,
)
from autoware_system_designer.generator.ros2_launcher.generate_node_launcher import (  # noqa: E402
    generate_node_launcher,
)
from autoware_system_designer.registry.node_design import BaseNotFoundError, load_node_design  # noqa: E402
from autoware_system_designer.workspace.manifest import load_workspace_manifest  # noqa: E402


def _package_dir(node_yaml_path: str) -> Path:
    """Directory of the package holding a design file, as written: a package linked into the workspace
    resolves to a directory outside it."""
    parents = Path(os.path.abspath(node_yaml_path)).parents
    return next((directory for directory in parents if (directory / "package.xml").is_file()), parents[0])


@lru_cache(maxsize=None)
def _workspace_design_files(package_dir: Path, workspace_root: Optional[str]) -> List[str]:
    """Design files of the workspace holding a package."""
    with tempfile.TemporaryDirectory() as manifest_dir:
        command = [sys.executable, str(SCRIPT_DIR / "collect_system_design_manifests.py")]
        command += [str(package_dir), manifest_dir, str(package_dir), "--package-map-mode", "source"]
        if workspace_root:
            command += ["--workspace-root", workspace_root]
        subprocess.run(command, check=True, stdout=subprocess.DEVNULL)
        return load_workspace_manifest(manifest_dir).design_files


def run(node_yaml_paths: List[str], launch_file_dir: str, workspace_root: Optional[str] = None) -> int:
    configure_split_stream_logging(
        level=logging.INFO,
        formatter=logging.Formatter("%(asctime)s - %(levelname)s - %(message)s"),
    )
    logger = logging.getLogger(__name__)

    # Every file is attempted, so one run reports all invalid configs.
    failed = 0
    for node_yaml_path in node_yaml_paths:
        try:
            workspace_files = partial(_workspace_design_files, _package_dir(node_yaml_path), workspace_root)
            node = load_node_design(node_yaml_path, node_yaml_paths, workspace_files)
            output_path = generate_node_launcher(node, launch_file_dir)
        except BaseNotFoundError as exc:
            # The base may be installed without its sources in the workspace.
            logger.warning(f"No launcher for {node_yaml_path}: {exc}")
            continue
        except (ValidationError, NodeConfigurationError) as exc:
            logger.error(f"Invalid node config: {exc}")
            failed += 1
            continue
        except Exception as exc:
            logger.error(f"Failed to generate launcher for {node_yaml_path}: {exc}")
            failed += 1
            continue
        if output_path is None:
            logger.info(f"No launcher for design-only node: {node_yaml_path}")
        else:
            logger.info(f"Saved launcher to: {output_path}")

    return 1 if failed else 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Generate ROS 2 launch XML files for node config YAMLs")
    parser.add_argument("node_yaml", nargs="+", help="Path(s) to '<Name>.node.yaml'")
    parser.add_argument("output_dir", help="Directory to write '<name>.launch.xml'")
    parser.add_argument(
        "--workspace-root",
        help="Colcon workspace root, searched for the base of a variant the given files do not declare",
    )

    args = parser.parse_args(argv)
    return run(args.node_yaml, args.output_dir, args.workspace_root)


if __name__ == "__main__":
    raise SystemExit(main())
