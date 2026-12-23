"""Tests for InstructionFinder (see ../apis/instructions.py).

Builds a small SimDB-format database with gen_instructions_test_db.py (pure
Python, no C++ compiler needed -- see that module for the exact data and the
collection-record wire format), then exercises InstructionFinder.find_instructions()
against it: whole-database search, single cycle/tick lookups, cycle and tick
ranges, hex/decimal opcode normalization, and the range/filter validation errors.

Run with: python3 -m unittest python/argos/ai/tests/test_instructions.py -v
"""
import os
import shutil
import sys
import tempfile
import unittest

THIS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(THIS_DIR, "..", "..", "..", ".."))
APIS_DIR = os.path.join(REPO_ROOT, "python", "argos", "ai", "apis")

sys.path.insert(0, THIS_DIR)
sys.path.insert(0, APIS_DIR)

import gen_instructions_test_db as gen  # noqa: E402  (import after sys.path setup)
from instructions import InstructionFinder  # noqa: E402


def _as_tuples(results):
    # (elem_path, tick, bin, uid) is enough to uniquely identify each expected match.
    return {(r["elem_path"], r["tick"], r["bin"], r["fields"]["uid"]) for r in results}


class InstructionFinderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp_dir = tempfile.mkdtemp(prefix="simdb_instructions_test_")
        cls.db_path = os.path.join(cls.tmp_dir, "instructions_test.db")
        gen.generate(cls.db_path)
        cls.finder = InstructionFinder(cls.db_path)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp_dir, ignore_errors=True)

    # --- whole-database search ---

    def test_find_whole_database_by_mnemonic(self):
        results = self.finder.find_instructions({"mnemonic": "addi"})
        expected = {
            (gen.SCALAR_PATH, 10, None, 1),
            (gen.SCALAR_PATH, 20, None, 2),
            (gen.SCALAR_PATH, 50, None, 5),
            (gen.CONTAINER_PATH, 10, 0, 10),
            (gen.CONTAINER_PATH, 20, 1, 12),
            (gen.CONTAINER_PATH, 30, 0, 12),
        }
        self.assertEqual(_as_tuples(results), expected)

    def test_results_sorted_by_tick_then_path(self):
        results = self.finder.find_instructions({"mnemonic": "addi"})
        keys = [(r["tick"], r["elem_path"]) for r in results]
        self.assertEqual(keys, sorted(keys))

    def test_no_matches_returns_empty_list(self):
        self.assertEqual(self.finder.find_instructions({"mnemonic": "nonexistent"}), [])

    # --- single cycle / tick lookups ---

    def test_single_cycle_lookup(self):
        results = self.finder.find_instructions({"cycle": 3, "clk": gen.CLOCK_NAME, "mnemonic": "addi"})
        self.assertEqual(_as_tuples(results), {(gen.CONTAINER_PATH, 30, 0, 12)})
        self.assertEqual(results[0]["cycle"], 3)
        self.assertEqual(results[0]["clock"], gen.CLOCK_NAME)
        self.assertEqual(results[0]["fields"], {"opcode": "0x3", "mnemonic": "addi", "uid": 12})

    def test_single_tick_lookup_needs_no_clock(self):
        results = self.finder.find_instructions({"tick": 40})
        self.assertEqual(_as_tuples(results), {(gen.SCALAR_PATH, 40, None, 4), (gen.CONTAINER_PATH, 40, 0, 13)})

    # --- ranges ---

    def test_cycle_range_with_hex_opcode(self):
        results = self.finder.find_instructions(
            {"start_cycle": 2, "end_cycle": 4, "clk": gen.CLOCK_NAME, "opcode": 0xDEADBEEF}
        )
        expected = {
            (gen.CONTAINER_PATH, 30, 1, 13),
            (gen.SCALAR_PATH, 40, None, 4),
            (gen.CONTAINER_PATH, 40, 0, 13),
        }
        self.assertEqual(_as_tuples(results), expected)

    def test_tick_range_defaults_clock_not_required(self):
        results = self.finder.find_instructions({"start_tick": 15, "end_tick": 35, "mnemonic": "addi"})
        expected = {
            (gen.SCALAR_PATH, 20, None, 2),
            (gen.CONTAINER_PATH, 20, 1, 12),
            (gen.CONTAINER_PATH, 30, 0, 12),
        }
        self.assertEqual(_as_tuples(results), expected)

    def test_start_cycle_only_defaults_end_to_database_end(self):
        results = self.finder.find_instructions({"start_cycle": 4, "clk": gen.CLOCK_NAME, "mnemonic": "addi"})
        self.assertEqual(_as_tuples(results), {(gen.SCALAR_PATH, 50, None, 5)})

    # --- value normalization ---

    def test_opcode_matches_as_hex_string_or_int(self):
        by_int = self.finder.find_instructions({"cycle": 1, "clk": gen.CLOCK_NAME, "opcode": 0xDEADBEEF})
        by_str = self.finder.find_instructions({"cycle": 1, "clk": gen.CLOCK_NAME, "opcode": "0xdeadbeef"})
        expected = {(gen.SCALAR_PATH, 10, None, 1)}
        self.assertEqual(_as_tuples(by_int), expected)
        self.assertEqual(_as_tuples(by_str), expected)

    # --- validation errors ---

    def test_cycle_without_clk_raises(self):
        with self.assertRaises(ValueError):
            self.finder.find_instructions({"cycle": 1})

    def test_unknown_clock_raises(self):
        with self.assertRaises(ValueError):
            self.finder.find_instructions({"cycle": 1, "clk": "bogus_clk"})

    def test_mixing_cycle_and_tick_raises(self):
        with self.assertRaises(ValueError):
            self.finder.find_instructions({"cycle": 1, "tick": 5, "clk": gen.CLOCK_NAME})

    def test_cycle_with_start_cycle_raises(self):
        with self.assertRaises(ValueError):
            self.finder.find_instructions({"cycle": 1, "start_cycle": 2, "clk": gen.CLOCK_NAME})

    def test_out_of_order_tick_range_raises(self):
        with self.assertRaises(ValueError):
            self.finder.find_instructions({"start_tick": 50, "end_tick": 10})

    def test_missing_database_file_raises(self):
        with self.assertRaises(ValueError):
            InstructionFinder("/no/such/file.db")


if __name__ == "__main__":
    unittest.main()
