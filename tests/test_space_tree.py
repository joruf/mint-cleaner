import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from services.space_tree import (  # noqa: E402
    MAX_CHILDREN,
    SpaceEntry,
    build_tree,
    flatten,
    measure_matches,
    merge_entries,
)


def entry(path, size, *keys):
    return SpaceEntry(path, size, set(keys))


class MeasureMatchesTests(unittest.TestCase):
    def test_measures_each_glob_match_and_skips_protected_and_missing(self):
        with tempfile.TemporaryDirectory() as root:
            for name in ("a", "b", "keep"):
                os.makedirs(os.path.join(root, name))
            sizes = {os.path.join(root, "a"): 5, os.path.join(root, "b"): 7}
            result = measure_matches(
                [os.path.join(root, "*"), os.path.join(root, "missing")],
                lambda path: sizes.get(path, 1),
                lambda path: path.endswith("keep"),
            )
        self.assertEqual(sorted(size for _path, size in result), [5, 7])

    def test_same_path_from_two_patterns_is_counted_once(self):
        with tempfile.TemporaryDirectory() as root:
            result = measure_matches([root, root + "/"], lambda _p: 3, lambda _p: False)
        self.assertEqual(len(result), 1)


class MergeTests(unittest.TestCase):
    def test_one_entry_per_path_with_all_keys(self):
        merged = merge_entries({"apt": [("/x", 4)], "apt_cache": [("/x", 4), ("/y", 1)]})
        self.assertEqual(merged["/x"].keys, {"apt", "apt_cache"})
        self.assertEqual(len(merged), 2)


class BuildTreeTests(unittest.TestCase):
    def setUp(self):
        self.entries = {
            "/var/cache/apt/archives": entry("/var/cache/apt/archives", 300, "apt"),
            "/var/log/journal": entry("/var/log/journal", 100, "journal"),
            "/home/u/.cache/pip": entry("/home/u/.cache/pip", 50, "lang"),
            "/home/u/.cache/mesa": entry("/home/u/.cache/mesa", 10, "lang"),
        }

    def test_splits_system_and_user_and_sums_sizes(self):
        root = build_tree(self.entries, {"apt", "journal", "lang"}, "/home/u", "u")
        self.assertEqual([c.name for c in root.children], ["System (root)", "User (u)"])
        self.assertEqual(root.size, 460)
        self.assertEqual(root.children[0].size, 400)
        self.assertEqual(root.children[1].size, 60)

    def test_system_branch_stays_first_even_when_smaller(self):
        entries = {"/var/x": entry("/var/x", 1, "tmp"), "/home/u/y": entry("/home/u/y", 9, "tmp")}
        root = build_tree(entries, {"tmp"}, "/home/u", "u")
        self.assertEqual([c.name for c in root.children], ["System (root)", "User (u)"])

    def test_only_selected_categories_count(self):
        root = build_tree(self.entries, {"journal"}, "/home/u", "u")
        self.assertEqual(root.size, 100)
        self.assertEqual([c.name for c in root.children], ["System (root)"])

    def test_single_child_chains_are_joined(self):
        root = build_tree(self.entries, {"apt"}, "/home/u", "u")
        system = root.children[0]
        self.assertEqual([c.name for c in system.children], ["var/cache/apt/archives"])
        self.assertEqual(system.children[0].path, "/var/cache/apt/archives")

    def test_children_are_sorted_largest_first(self):
        root = build_tree(self.entries, {"apt", "journal"}, "/home/u", "u")
        var = root.children[0].children[0]
        self.assertEqual(var.name, "var")
        self.assertEqual([c.name for c in var.children], ["cache/apt/archives", "log/journal"])

    def test_entry_inside_another_entry_is_not_counted_twice(self):
        entries = {
            "/var/cache/apt/archives": entry("/var/cache/apt/archives", 300, "apt"),
            "/var/cache/apt/archives/partial": entry("/var/cache/apt/archives/partial", 20, "apt"),
        }
        root = build_tree(entries, {"apt"}, "/home/u", "u")
        self.assertEqual(root.size, 300)

    def test_long_lists_are_capped(self):
        entries = {
            f"/tmp/f{i}": entry(f"/tmp/f{i}", i + 1, "tmp") for i in range(MAX_CHILDREN + 20)
        }
        root = build_tree(entries, {"tmp"}, "/home/u", "u")
        tmp = root.children[0].children[0]
        self.assertEqual(len(tmp.children), MAX_CHILDREN)
        self.assertTrue(tmp.children[-1].name.startswith("..."))
        self.assertEqual(tmp.size, sum(range(1, MAX_CHILDREN + 21)))
        self.assertEqual(len(flatten(root)), MAX_CHILDREN + 3)

    def test_nothing_selected_gives_an_empty_tree(self):
        root = build_tree(self.entries, set(), "/home/u", "u")
        self.assertEqual(root.size, 0)
        self.assertEqual(root.children, [])


if __name__ == "__main__":
    unittest.main()
