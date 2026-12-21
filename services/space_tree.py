#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Directory tree of the space a cleanup would free.

Pure standard library code without Tk, so it can run in a background thread and
inside the privileged helper. The scan collects one entry per matched path, the
views turn the entries of the selected categories into a tree.
"""

import glob
import os
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

# Children per node that are listed individually, the rest is merged into one row.
MAX_CHILDREN = 60


@dataclass
class SpaceEntry:
    """
    One matched path and the categories that would clean it.
    """

    path: str
    size: int
    keys: Set[str] = field(default_factory=set)


@dataclass
class SpaceNode:
    """
    One row of the directory tree.
    """

    name: str
    path: str
    size: int = 0
    children: List["SpaceNode"] = field(default_factory=list)
    parent: Optional["SpaceNode"] = None
    is_entry: bool = False

    def depth(self) -> int:
        """
        Count the ancestors of this node.

        :return: 0 for the root.
        """
        level = 0
        node = self.parent
        while node is not None:
            level += 1
            node = node.parent
        return level


def measure_matches(
    patterns: Sequence[str],
    size_of_path: Callable[[str], int],
    is_protected: Callable[[str], bool],
) -> List[Tuple[str, int]]:
    """
    Expand glob patterns and measure every match on its own.

    :param patterns: File or directory patterns, ~ is expanded.
    :param size_of_path: Size function for one concrete path.
    :param is_protected: Predicate for paths that are never touched.
    :return: List of (absolute path, size in bytes) without protected paths.
    """
    seen: Set[str] = set()
    out: List[Tuple[str, int]] = []
    for pattern in patterns:
        expanded = os.path.expanduser(pattern)
        matches = glob.glob(expanded) if glob.has_magic(expanded) else [expanded]
        for match in matches:
            path = os.path.abspath(match)
            if path in seen or not os.path.lexists(path) or is_protected(path):
                continue
            seen.add(path)
            try:
                out.append((path, int(size_of_path(path))))
            except Exception:
                continue
    return out


def merge_entries(
    per_key: Dict[str, Iterable[Tuple[str, int]]],
) -> Dict[str, SpaceEntry]:
    """
    Combine the matches of all categories, one entry per path.

    :param per_key: Category key to its (path, size) matches.
    :return: Mapping of path to entry with every category that matches it.
    """
    merged: Dict[str, SpaceEntry] = {}
    for key, matches in per_key.items():
        for path, size in matches:
            entry = merged.get(path)
            if entry is None:
                merged[path] = SpaceEntry(path, size, {key})
            else:
                entry.keys.add(key)
                entry.size = max(entry.size, size)
    return merged


def _drop_nested(paths: Iterable[str]) -> List[str]:
    """
    Remove paths that lie inside another path of the same list.

    :param paths: Absolute paths.
    :return: Paths without descendants of other listed paths, sorted.
    """
    kept: List[str] = []
    for path in sorted(set(paths)):
        if kept and (path == kept[-1] or path.startswith(kept[-1].rstrip(os.sep) + os.sep)):
            continue
        kept.append(path)
    return kept


def unique_bytes(entries: Dict[str, SpaceEntry], keys: Set[str]) -> Tuple[int, Set[str]]:
    """
    Count the bytes the given categories would free, every path only once.

    Categories overlap (the APT cleanup and the APT cache name the same folder,
    ~/.cache is partly a Firefox cache), so adding their sizes counts space twice.

    :param entries: Merged entries of the last scan.
    :param keys: Category keys to count.
    :return: (bytes, keys that have at least one entry)
    """
    chosen = {path: entry for path, entry in entries.items() if entry.keys & keys}
    covered: Set[str] = set()
    for entry in chosen.values():
        covered |= entry.keys & keys
    return sum(chosen[path].size for path in _drop_nested(chosen)), covered


def build_tree(
    entries: Dict[str, SpaceEntry],
    selected_keys: Set[str],
    home: str,
    username: str,
) -> SpaceNode:
    """
    Build the tree of everything the selected categories would free.

    The first level splits into the system part and the home directory of the
    user. Chains of folders with a single child are shown as one row such as
    "var/cache". A node never has more than MAX_CHILDREN rows, the smallest are
    merged into one "... more" row.

    :param entries: Merged entries of the last scan.
    :param selected_keys: Category keys that are currently checked.
    :param home: Home directory of the user.
    :param username: Name shown on the user branch.
    :return: Root node, its size is the sum of both branches.
    """
    chosen = {
        path: entry
        for path, entry in entries.items()
        if entry.keys & selected_keys and entry.size > 0
    }
    root = SpaceNode("Freeable space", "")
    home = os.path.abspath(home)
    branches = {
        "system": SpaceNode("System (root)", "/", parent=root),
        "user": SpaceNode(f"User ({username})", home, parent=root),
    }

    for path in _drop_nested(chosen):
        under_home = path == home or path.startswith(home + os.sep)
        branch = branches["user" if under_home else "system"]
        base = home if under_home else "/"
        relative = os.path.relpath(path, base)
        node = branch
        walked = base
        for part in [p for p in relative.split(os.sep) if p and p != "."]:
            walked = os.path.join(walked, part)
            child = next((c for c in node.children if c.name == part), None)
            if child is None:
                child = SpaceNode(part, walked, parent=node)
                node.children.append(child)
            node = child
        node.size = chosen[path].size
        node.is_entry = True

    for branch in branches.values():
        if branch.children:
            root.children.append(branch)
    _finish(root)
    return root


def _finish(node: SpaceNode) -> None:
    """
    Sum sizes upwards, merge single child chains, sort and cap every level.

    :param node: Node whose subtree is finished in place.
    """
    for child in node.children:
        _finish(child)
    if node.children:
        node.size += sum(child.size for child in node.children)
    if node.parent is not None:
        node.children.sort(key=lambda child: child.size, reverse=True)
    if len(node.children) > MAX_CHILDREN:
        rest = node.children[MAX_CHILDREN - 1:]
        more = SpaceNode(
            f"... {len(rest)} more",
            node.path,
            size=sum(child.size for child in rest),
            parent=node,
            is_entry=True,
        )
        node.children = node.children[:MAX_CHILDREN - 1] + [more]

    # A folder that only leads to one folder and is not cleaned itself is joined
    # with it, so "var" and "cache" read as "var/cache".
    # The two branches below the root keep their names.
    if node.parent is not None and node.parent.parent is not None and not node.is_entry:
        while len(node.children) == 1 and not node.is_entry:
            only = node.children[0]
            node.name = f"{node.name}/{only.name}"
            node.path = only.path
            node.is_entry = only.is_entry
            node.children = only.children
            for grandchild in node.children:
                grandchild.parent = node


def flatten(node: SpaceNode) -> List[SpaceNode]:
    """
    List a node and all its descendants, parents first.

    :param node: Start node.
    :return: Nodes in depth first order.
    """
    out = [node]
    for child in node.children:
        out.extend(flatten(child))
    return out
