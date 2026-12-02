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

"""YAML configuration parser with caching support."""

import copy
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional, Tuple, Union

import yaml

from autoware_system_designer.common.deployment_config import deploy_config
from autoware_system_designer.common.exceptions import ValidationError
from autoware_system_designer.common.parameter_types import EXPONENT_FLOAT

logger = logging.getLogger(__name__)


def _exponent_float_loader(base):
    """Loader reading a plain scalar in exponent notation (1e-3) as a float, as rcl and YAML 1.2 do."""

    class Loader(base):
        pass

    Loader.add_implicit_resolver("tag:yaml.org,2002:float", EXPONENT_FLOAT, list("-+0123456789."))
    return Loader


# libyaml-backed loader when PyYAML is built with it.
_SafeLoader = _exponent_float_loader(getattr(yaml, "CSafeLoader", yaml.SafeLoader))
_PythonSafeLoader = _exponent_float_loader(yaml.SafeLoader)


@dataclass
class _CacheEntry:
    """Parsed file content, valid while the file's stamp on disk is unchanged."""

    stamp: Tuple[int, int]
    data: Dict[str, Any]
    source_map: Dict[str, Dict[str, int]]


class YamlParser:
    """YAML parser with caching and validation."""

    def __init__(self, cache_enabled: bool = None):
        """Initialize YAML parser.

        Args:
            cache_enabled: Whether to enable caching. If None, uses global config.
        """
        self.cache_enabled = cache_enabled if cache_enabled is not None else deploy_config.cache_enabled
        self._cache: Dict[Path, _CacheEntry] = {}

    @staticmethod
    def _stamp(path: Path) -> Tuple[int, int]:
        """Modification time and size of the file; a cache entry is valid while they match."""
        stat = path.stat()
        return stat.st_mtime_ns, stat.st_size

    def _cached(self, path: Path, stamp: Tuple[int, int]) -> Optional[_CacheEntry]:
        entry = self._cache.get(path) if self.cache_enabled else None
        return entry if entry is not None and entry.stamp == stamp else None

    @staticmethod
    def _json_pointer_escape(token: str) -> str:
        # JSON Pointer escaping: "~" -> "~0", "/" -> "~1"
        return token.replace("~", "~0").replace("/", "~1")

    @classmethod
    def _build_source_map(cls, root) -> Dict[str, Dict[str, int]]:
        """Map JSON-pointer-like paths of a composed node tree to 1-based line/column."""
        source_map: Dict[str, Dict[str, int]] = {}

        def _walk(node, path: str) -> None:
            mark = node.start_mark
            if mark is not None:
                # PyYAML uses 0-based line/column
                source_map[path] = {"line": mark.line + 1, "column": mark.column + 1}

            if isinstance(node, yaml.nodes.MappingNode):
                for key_node, value_node in node.value:
                    key = getattr(key_node, "value", None)
                    if key is None:
                        continue
                    _walk(value_node, f"{path}/{cls._json_pointer_escape(str(key))}")
            elif isinstance(node, yaml.nodes.SequenceNode):
                for idx, item_node in enumerate(node.value):
                    _walk(item_node, f"{path}/{idx}")

        _walk(root, "")
        return source_map

    @classmethod
    def _parse_with(cls, loader_cls, content: str) -> Tuple[Dict[str, Any], Dict[str, Dict[str, int]]]:
        """Data and source map of one YAML document, both taken from a single composed node tree."""
        loader = loader_cls(content)
        try:
            root = loader.get_single_node()
            if root is None:
                return {}, {}
            # Construction flattens merge keys in place; the source map reads the tree as written.
            source_map = cls._build_source_map(root)
            config_data = loader.construct_document(root)
            return ({} if config_data is None else config_data), source_map
        finally:
            loader.dispose()

    @classmethod
    def _parse(cls, content: str) -> Tuple[Dict[str, Any], Dict[str, Dict[str, int]]]:
        """Parse one YAML document; a syntax error is reported by the pure-Python loader, which quotes the source."""
        try:
            return cls._parse_with(_SafeLoader, content)
        except yaml.YAMLError:
            if not hasattr(yaml, "CSafeLoader"):
                raise
            return cls._parse_with(_PythonSafeLoader, content)

    def _load(self, file_path: Union[str, Path]) -> _CacheEntry:
        """Parsed content of a file, served from the cache while its stamp is unchanged."""
        path = Path(file_path)

        if not path.exists():
            raise ValidationError(f"Configuration file not found: {path}")

        if not path.is_file():
            raise ValidationError(f"Path is not a file: {path}")

        stamp = self._stamp(path)
        entry = self._cached(path, stamp)
        if entry is not None:
            logger.debug(f"Loading configuration from cache: {path}")
            return entry

        try:
            logger.debug(f"Loading configuration file: {path}")
            entry = _CacheEntry(stamp, *self._parse(path.read_text(encoding="utf-8")))
        except yaml.YAMLError as exc:
            raise ValidationError(f"Failed to parse YAML file {path}: {exc}")
        except Exception as exc:
            raise ValidationError(f"Failed to read configuration file {path}: {exc}")

        if self.cache_enabled:
            self._cache[path] = entry
        return entry

    def load_config_with_source(self, file_path: Union[str, Path]) -> Tuple[Dict[str, Any], Dict[str, Dict[str, int]]]:
        """Load YAML configuration file and return (data, source_map).

        source_map keys are JSON-pointer-like YAML paths (e.g. "/parameters/0/value").
        Values contain 1-based line/column.
        """
        entry = self._load(file_path)
        # Callers own the returned data; the cache keeps a private copy.
        return copy.deepcopy(entry.data), entry.source_map

    def load_config_from_string_with_source(self, content: str) -> Tuple[Dict[str, Any], Dict[str, Dict[str, int]]]:
        """Load YAML configuration from string content and return (data, source_map)."""
        try:
            return self._parse(content)
        except yaml.YAMLError as exc:
            raise ValidationError(f"Failed to parse YAML content: {exc}")
        except Exception as exc:
            raise ValidationError(f"Failed to process configuration content: {exc}")

    def load_config(self, file_path: Union[str, Path]) -> Dict[str, Any]:
        """Load YAML configuration file.

        Args:
            file_path: Path to YAML file

        Returns:
            Parsed YAML content as dictionary

        Raises:
            ValidationError: If file cannot be read or parsed
        """
        # Callers own the returned data; the cache keeps a private copy.
        return copy.deepcopy(self._load(file_path).data)

    def peek(self, file_path: Union[str, Path], key: str) -> Any:
        """Top-level value of a YAML mapping file, read without copying the document; None when absent."""
        data = self._load(file_path).data
        if not isinstance(data, dict):
            raise ValidationError(f"Root of {file_path} is not a mapping")
        return data.get(key)

    def load_config_from_string(self, content: str) -> Dict[str, Any]:
        """Load YAML configuration from string content.

        Args:
            content: YAML string content

        Returns:
            Parsed YAML content as dictionary

        Raises:
            ValidationError: If content cannot be parsed
        """
        return self.load_config_from_string_with_source(content)[0]

    def load_config_list(self, file_list_path: Union[str, Path]) -> Dict[str, Any]:
        """Load configuration files from a list file.

        Args:
            file_list_path: Path to text file containing list of YAML file paths

        Returns:
            Dictionary mapping file paths to their configurations

        Raises:
            ValidationError: If list file cannot be read
        """
        list_path = Path(file_list_path)

        if not list_path.exists():
            raise ValidationError(f"File list not found: {list_path}")

        try:
            with open(list_path, "r", encoding="utf-8") as file:
                file_paths = [line.strip() for line in file.readlines() if line.strip()]

            configs = {}
            for file_path in file_paths:
                path = Path(file_path)
                if not path.is_absolute():
                    # Make path relative to the list file's directory
                    path = list_path.parent / path

                configs[str(path)] = self.load_config(path)

            return configs

        except Exception as exc:
            raise ValidationError(f"Failed to read file list {list_path}: {exc}")

    def clear_cache(self):
        """Clear the configuration cache."""
        self._cache.clear()
        logger.debug("Configuration cache cleared")


# Global parser instance
yaml_parser = YamlParser()
