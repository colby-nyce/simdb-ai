# Instruction search APIs for Argos AI agents.
import os
import sys

# These model classes live under python/argos/viewer and are pure Python/sqlite3 (no
# wx), so they can be reused headlessly here. See test/argos-integ/compare.py for the
# same construction pattern (DataTypeInspector -> SimHierarchy -> DataRetriever).
_ARGOS_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if _ARGOS_ROOT not in sys.path:
    sys.path.insert(0, _ARGOS_ROOT)

from viewer.model.dtype_inspector import DataTypeInspector  # noqa: E402
from viewer.model.simhier import SimHierarchy  # noqa: E402
from viewer.model.data_retriever import DataRetriever  # noqa: E402


class _StubInspector:
    # DataRetriever only calls this when ResetToDefaultViewSettings()/ApplyViewSettings()/
    # Set*Column() change which struct fields are displayed, none of which InstructionFinder uses.
    def RefreshWidgetsOnAllTabs(self):
        pass


class _StubFrame:
    inspector = _StubInspector()


def _normalize(value):
    """Normalize a filter/field value for equality comparisons: ints and numeric
    strings (decimal or 0x-prefixed hex) compare equal regardless of base or
    formatting (so opcode=0xdeadbeef matches a field stored as either the string
    "0xdeadbeef" or the integer 3735928559); everything else compares as a plain
    string (so mnemonic="addi" matches the string "addi")."""
    if isinstance(value, bool) or isinstance(value, int):
        return value
    text = str(value)
    try:
        return int(text, 0)
    except ValueError:
        return text


class InstructionFinder:
    """Searches a SimDB database for collected struct instances (e.g. instructions)
    that match a set of filters, over a cycle or tick range.
    """

    def __init__(self, db_file):
        assert isinstance(db_file, str)
        if not os.path.isfile(db_file):
            raise ValueError(f"Database file does not exist: {db_file}")

        self.__dtype_inspector = DataTypeInspector(db_file)
        self.__simhier = SimHierarchy(self.__dtype_inspector.connection, self.__dtype_inspector)
        self.__data_retriever = DataRetriever(_StubFrame(), db_file, self.__simhier, self.__dtype_inspector)
        self.__clocks_by_id = None    # lazily loaded: {clock_id: (name, period)}
        self.__clocks_by_name = None  # lazily loaded: {name: (clock_id, period)}

    def find_instructions(self, filters: dict):
        """Locate all instructions (collected struct instances) that match the given filters.

        'filters' is a dict that may contain any of the following range keys, plus any
        number of data constraints (field_name=value pairs) that a match's fields must
        satisfy:

            start_cycle, end_cycle, clk  -> search [start_cycle, end_cycle] on clock 'clk'
                                             (start/end default to the whole database when
                                             either is omitted)
            cycle, clk                   -> search only that single cycle on clock 'clk'
            start_tick, end_tick         -> search [start_tick, end_tick] in raw ticks
                                             (no clock needed; defaults as above)
            tick                         -> search only that single tick
            (none of the above)          -> search the whole database

        Every other key in 'filters' is a data constraint: a match's field of that name
        must be present and compare equal to the given value (see _normalize()).

        Example:
            find_instructions(start_cycle=40000, opcode=0xdeadbeef, clk="core_clk")
                -> search 40000 to end for any instructions with opcode 0xdeadbeef
            find_instructions(start_cycle=10000, end_cycle=80000, mnemonic="addi", clk="core_clk")
                -> search 10000 to 80000 for instructions with mnemonic "addi"

        Returns a list of dicts, one per match, sorted by tick then elem_path:
            {'elem_path', 'tick', 'cycle', 'clock', 'bin', 'fields'}
        'cycle'/'clock' describe the matched element's own clock (None/'' if it has none,
        or if that clock's period is unknown). 'bin' is the container slot index the
        struct was found in, or None if it came from a scalar (non-container) struct.
        """
        filters = dict(filters)
        clk = filters.pop("clk", None)
        start_tick, end_tick = self.__ResolveTickRange(filters, clk)

        data_constraints = [(str(k), _normalize(v)) for k, v in filters.items()]
        return self.__FindMatches(start_tick, end_tick, data_constraints)

    # --- range resolution ---

    def __ResolveTickRange(self, filters, clk):
        has_cycle = any(k in filters for k in ("cycle", "start_cycle", "end_cycle"))
        has_tick = any(k in filters for k in ("tick", "start_tick", "end_tick"))

        if has_cycle and has_tick:
            raise ValueError(
                "Cannot mix cycle filters (cycle/start_cycle/end_cycle) with "
                "tick filters (tick/start_tick/end_tick)"
            )
        if "cycle" in filters and ("start_cycle" in filters or "end_cycle" in filters):
            raise ValueError("Cannot combine 'cycle' with 'start_cycle'/'end_cycle'")
        if "tick" in filters and ("start_tick" in filters or "end_tick" in filters):
            raise ValueError("Cannot combine 'tick' with 'start_tick'/'end_tick'")

        if has_cycle:
            if not clk:
                raise ValueError("A clock ('clk') must be supplied when searching by cycle")
            _, period = self.__GetClockByName(clk)

            if "cycle" in filters:
                tick = int(filters.pop("cycle")) * period
                return tick, tick

            db_start_tick, db_end_tick = self.__GetDatabaseTickRange()
            start_cycle = filters.pop("start_cycle", None)
            end_cycle = filters.pop("end_cycle", None)
            start_tick = int(start_cycle) * period if start_cycle is not None else db_start_tick
            end_tick = int(end_cycle) * period if end_cycle is not None else db_end_tick
        elif has_tick:
            if "tick" in filters:
                tick = int(filters.pop("tick"))
                return tick, tick

            db_start_tick, db_end_tick = self.__GetDatabaseTickRange()
            start_tick_val = filters.pop("start_tick", None)
            end_tick_val = filters.pop("end_tick", None)
            start_tick = int(start_tick_val) if start_tick_val is not None else db_start_tick
            end_tick = int(end_tick_val) if end_tick_val is not None else db_end_tick
        else:
            start_tick, end_tick = self.__GetDatabaseTickRange()

        if start_tick > end_tick:
            raise ValueError(f"Range is out of order ({start_tick} > {end_tick})")

        return start_tick, end_tick

    def __GetDatabaseTickRange(self):
        cursor = self.__dtype_inspector.connection.cursor()
        cursor.execute("SELECT MIN(Timestamp), MAX(Timestamp) FROM Timestamps")
        start_tick, end_tick = cursor.fetchone()
        return int(start_tick), int(end_tick)

    def __LoadClocks(self):
        if self.__clocks_by_id is None:
            cursor = self.__dtype_inspector.connection.cursor()
            cursor.execute("SELECT Id, Name, Period FROM Clocks")
            rows = cursor.fetchall()
            self.__clocks_by_id = {row[0]: (row[1], row[2]) for row in rows}
            self.__clocks_by_name = {row[1]: (row[0], row[2]) for row in rows}

    def __GetClockByName(self, name):
        self.__LoadClocks()
        clock = self.__clocks_by_name.get(name)
        if clock is None:
            raise ValueError(f"No such clock: {name}")
        return clock

    def __GetClockForElemPath(self, elem_path):
        self.__LoadClocks()
        clk_id = self.__simhier.GetMetaAtPath(elem_path, "ClkID")
        return self.__clocks_by_id.get(clk_id, ("", None))

    # --- matching ---

    @staticmethod
    def __IsStruct(value):
        # Structs are lists of (name, value) pairs. Plain scalars have no names to
        # match against.
        return isinstance(value, (list, tuple)) and all(
            isinstance(pair, (list, tuple)) and len(pair) == 2 and isinstance(pair[0], str)
            for pair in value
        )

    def __FindMatches(self, start_tick, end_tick, data_constraints):
        elem_paths = self.__simhier.GetItemElemPaths()
        unpacked = self.__data_retriever.UnpackRange(start_tick, end_tick, elem_paths)

        def Matches(nvps):
            return all(nvps.get(k) == v for k, v in data_constraints)

        results = []
        for elem_path, vals in unpacked.items():
            clock_name, period = self.__GetClockForElemPath(elem_path)
            for tick, data in zip(vals["TimeVals"], vals["DataVals"]):
                if not data:
                    continue

                # A scalar struct holds one list of pairs; a container holds one such
                # list per occupied bin (or None for an empty bin).
                if self.__IsStruct(data):
                    bins = [(None, data)]
                elif isinstance(data, (list, tuple)):
                    bins = [(i, d) for i, d in enumerate(data) if d and self.__IsStruct(d)]
                else:
                    bins = []

                for bin_idx, struct in bins:
                    nvps = {name: _normalize(value) for name, value in struct}
                    if Matches(nvps):
                        results.append({
                            "elem_path": elem_path,
                            "tick": int(tick),
                            "cycle": int(tick) // period if period else None,
                            "clock": clock_name,
                            "bin": bin_idx,
                            "fields": dict(struct),
                        })

        results.sort(key=lambda r: (r["tick"], r["elem_path"], -1 if r["bin"] is None else r["bin"]))
        return results
