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

"""Topic selectors of observations, evaluated over a plain table of published topics.

A selector is a YAML tree: a list is `any` of its items, a mapping holds one condition. The
combinators are `all`, `any` and `not`; every other key is an atom on one published topic.
The table holds one record per publisher; it knows nothing of the instance tree that built it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Tuple

COMBINATORS = ("all", "any", "not")
SCOPE_ATOMS = ("within", "outputs_of", "inputs_of")
SCOPE_KINDS = ("namespace", "component")
SIGNATURE_KEYS = ("entity", "package", "port")
ATOMS = ("topic", "message_type", "signature", "publisher", *SCOPE_ATOMS, "domain", "compute_unit")

# `${observed topic_list}` and `${observed message_type_list}` of a multiple observer, index-paired lists;
# `${observed topic}` and `${observed message_type}` of a single one.
OBSERVED_PATTERN = re.compile(r"\$\{observed\s+([^}]*)\}")
OBSERVED_KEYS = {"multiple": ("topic_list", "message_type_list"), "single": ("topic", "message_type")}
# Substitutions giving a list, so each is the whole value.
OBSERVED_LIST_KEYS = ("topic_list", "message_type_list")
# Substitutions giving the observed topic names.
OBSERVED_TOPIC_KEYS = ("topic_list", "topic")


def observed_mode(keys) -> Optional[str]:
    """Observer mode the `${observed ...}` keys of a node imply; None for none, "mixed" for keys of both modes."""
    modes = {mode for mode, mode_keys in OBSERVED_KEYS.items() for key in keys if key in mode_keys}
    if not modes:
        return None
    return modes.pop() if len(modes) == 1 else "mixed"


class SelectorError(ValueError):
    """A selector that does not parse; *path* is the YAML path of the faulty part, below the selector."""

    def __init__(self, message: str, path: str = ""):
        super().__init__(message)
        self.message = message
        self.path = path


@dataclass(frozen=True)
class TopicRecord:
    """One publisher of a topic, as a selector sees it.

    *topic* is the name in the publisher's domain; *names* gives the name in another domain, where a
    domain bridge carries it under another one. *subscribers* are the paths of the nodes reading it.
    *within*, *outputs_of* and *inputs_of* are the dotted references of the instances that hold the
    publisher, export the topic through a declared output, and receive it through a declared input.
    """

    topic: str
    message_type: str
    node: str
    port: str
    entity: str = ""
    package: str = ""
    domain: str = ""
    compute_unit: str = ""
    subscribers: Tuple[str, ...] = ()
    within: FrozenSet[str] = frozenset()
    outputs_of: FrozenSet[str] = frozenset()
    inputs_of: FrozenSet[str] = frozenset()
    names: Tuple[Tuple[str, str], ...] = ()

    def name_in(self, domain: Optional[str]) -> Optional[str]:
        """Name of the topic seen from *domain*: the publisher's own name without one, None where no bridge reaches."""
        if domain is None or not self.domain or domain == self.domain:
            return self.topic
        return dict(self.names).get(domain)


@dataclass(frozen=True)
class Selector:
    """A node of the selector tree: a combinator over *children*, or an atom with its *value*.

    *path* is the YAML path of the node below the selector root.
    """

    kind: str
    value: Any = None
    children: Tuple["Selector", ...] = ()
    path: str = ""

    def describe(self) -> str:
        if self.kind in COMBINATORS:
            return self.kind
        if isinstance(self.value, dict):
            return f"{self.kind}: " + ", ".join(f"{k}: {v}" for k, v in self.value.items())
        if isinstance(self.value, tuple):
            return f"{self.kind}: [{', '.join(self.value)}]"
        return f"{self.kind}: {self.value}"


@dataclass
class Selection:
    """Records a selector matches, and the atoms outside `not` that match no record of the table."""

    records: List[TopicRecord] = field(default_factory=list)
    unmatched: List[Selector] = field(default_factory=list)


# -------------------------------------------------------------------------
# Parsing
# -------------------------------------------------------------------------


def parse_selector(raw: Any, path: str = "") -> Selector:
    """Selector tree of a YAML selector; raises SelectorError at the first fault."""
    if isinstance(raw, list):
        if not raw:
            raise SelectorError("an empty list selects nothing", path)
        return Selector(
            "any", children=tuple(parse_selector(item, f"{path}/{idx}") for idx, item in enumerate(raw)), path=path
        )
    if not isinstance(raw, dict) or len(raw) != 1:
        raise SelectorError("a condition is a mapping of one key, or a list of conditions", path)
    ((key, value),) = raw.items()
    child_path = f"{path}/{key}"
    if key in ("all", "any"):
        if not isinstance(value, list) or not value:
            raise SelectorError(f"'{key}' takes a list of conditions", child_path)
        children = tuple(parse_selector(item, f"{child_path}/{idx}") for idx, item in enumerate(value))
        return Selector(key, children=children, path=path)
    if key == "not":
        return Selector("not", children=(parse_selector(value, child_path),), path=path)
    if key in ("topic", "message_type", "publisher"):
        return Selector(key, _text(value, key, child_path), path=path)
    if key == "signature":
        if not isinstance(value, dict) or not value or set(value) - set(SIGNATURE_KEYS):
            raise SelectorError(f"'signature' takes one or more of {list(SIGNATURE_KEYS)}", child_path)
        return Selector(key, {k: _text(v, k, f"{child_path}/{k}") for k, v in value.items()}, path=path)
    if key in SCOPE_ATOMS:
        if not isinstance(value, dict) or len(value) != 1 or next(iter(value)) not in SCOPE_KINDS:
            raise SelectorError(f"'{key}' takes one of {list(SCOPE_KINDS)}", child_path)
        ((kind, text),) = value.items()
        text = _text(text, kind, f"{child_path}/{kind}")
        if kind == "namespace":
            text = _namespace(text, f"{child_path}/{kind}")
        return Selector(key, {kind: text}, path=path)
    if key in ("domain", "compute_unit"):
        names = value if isinstance(value, list) else [value]
        if not names:
            raise SelectorError(f"'{key}' takes a name or a list of names", child_path)
        return Selector(key, tuple(_text(n, key, f"{child_path}") for n in names), path=path)
    raise SelectorError(f"unknown condition '{key}'; conditions are {list(COMBINATORS) + list(ATOMS)}", child_path)


def _text(value: Any, key: str, path: str) -> str:
    if not isinstance(value, str) or not value:
        raise SelectorError(f"'{key}' takes a non-empty string", path)
    return value


def _namespace(text: str, path: str) -> str:
    if not text.startswith("/"):
        raise SelectorError(f"namespace '{text}' is no absolute path", path)
    return "/" + "/".join(segment for segment in text.split("/") if segment)


def atoms(selector: Selector, negated: bool = False) -> List[Tuple[Selector, bool]]:
    """Atoms of the tree with whether a `not` holds them."""
    if selector.kind in COMBINATORS:
        inner = negated or selector.kind == "not"
        return [atom for child in selector.children for atom in atoms(child, inner)]
    return [(selector, negated)]


# -------------------------------------------------------------------------
# Globs
# -------------------------------------------------------------------------


@lru_cache(maxsize=None)
def compile_glob(pattern: str, separator: str) -> re.Pattern:
    """Regex of a glob: `**` any depth, `*` any text within one level, `?` one character of a level."""
    sep = re.escape(separator)
    parts: List[str] = []
    idx = 0
    while idx < len(pattern):
        if pattern.startswith("**", idx):
            follows = pattern[idx + 2 : idx + 2 + len(separator)] == separator
            precedes = idx == 0 or pattern[idx - len(separator) : idx] == separator
            if follows and precedes:
                # `a/**/b` matches `a/b` as well
                parts.append(f"(?:.*{sep})?")
                idx += 2 + len(separator)
            else:
                parts.append(".*")
                idx += 2
        elif pattern[idx] == "*":
            parts.append(f"[^{sep}]*")
            idx += 1
        elif pattern[idx] == "?":
            parts.append(f"[^{sep}]")
            idx += 1
        else:
            parts.append(re.escape(pattern[idx]))
            idx += 1
    return re.compile("".join(parts))


def glob_match(pattern: str, text: str, separator: str = "/") -> bool:
    return compile_glob(pattern, separator).fullmatch(text) is not None


def _inside(path: str, namespace: str) -> bool:
    return namespace == "/" or path == namespace or path.startswith(namespace + "/")


# -------------------------------------------------------------------------
# Evaluation
# -------------------------------------------------------------------------


def _entity(name: str) -> str:
    """Entity name without the `.node` suffix of its reference."""
    return name[: -len(".node")] if name.endswith(".node") else name


def _atom_matches(atom: Selector, record: TopicRecord, domain: Optional[str]) -> bool:
    kind, value = atom.kind, atom.value
    if kind == "topic":
        name = record.name_in(domain)
        return name is not None and glob_match(value, name)
    if kind == "message_type":
        return glob_match(value, record.message_type)
    if kind == "publisher":
        return glob_match(value, record.node)
    if kind == "signature":
        fields = {"entity": _entity(record.entity), "package": record.package, "port": record.port}
        return all(
            glob_match(_entity(pattern) if key == "entity" else pattern, fields[key], "\0")
            for key, pattern in value.items()
        )
    if kind in ("domain", "compute_unit"):
        return getattr(record, kind) in value
    if kind in SCOPE_ATOMS:
        ((scope, text),) = value.items()
        if scope == "component":
            return any(glob_match(text, ref, ".") for ref in getattr(record, kind))
        published_inside = _inside(record.node, text)
        if kind == "within":
            return published_inside
        read_inside = [_inside(path, text) for path in record.subscribers]
        if kind == "outputs_of":
            return published_inside and not all(read_inside)
        return not published_inside and any(read_inside)
    raise SelectorError(f"unknown condition '{kind}'", atom.path)


def matches(selector: Selector, record: TopicRecord, domain: Optional[str] = None) -> bool:
    """Whether *record*, seen from *domain*, meets the selector."""
    if selector.kind == "all":
        return all(matches(child, record, domain) for child in selector.children)
    if selector.kind == "any":
        return any(matches(child, record, domain) for child in selector.children)
    if selector.kind == "not":
        return not matches(selector.children[0], record, domain)
    return _atom_matches(selector, record, domain)


def evaluate(selector: Selector, records: Sequence[TopicRecord], domain: Optional[str] = None) -> Selection:
    """Records the selector matches, in table order, and its atoms outside `not` matching no record."""
    selection = Selection(records=[record for record in records if matches(selector, record, domain)])
    for atom, negated in atoms(selector):
        if not negated and not any(_atom_matches(atom, record, domain) for record in records):
            selection.unmatched.append(atom)
    return selection


def topics_by_name(records: Sequence[TopicRecord], domain: Optional[str] = None) -> Dict[str, List[TopicRecord]]:
    """Records grouped by the topic name seen from *domain*, names sorted."""
    grouped: Dict[str, List[TopicRecord]] = {}
    for record in records:
        grouped.setdefault(record.name_in(domain) or record.topic, []).append(record)
    return dict(sorted(grouped.items()))
