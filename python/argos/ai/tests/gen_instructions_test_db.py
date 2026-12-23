"""Builds a small, self-contained SimDB-format database for test_instructions.py.

Rather than compiling a C++ generator that drives SimDB's ArgosCollector (as
gen_schema_test_db.cpp does for the schema tables), this hand-assembles the
collection-side tables directly with sqlite3 and packs the "CollectionRecords"
blobs with the exact wire format that viewer.model.blob_iterator.BlobIterator
decodes (see that module and viewer.model.data_deserializers for the format).
This keeps the test runnable with plain python3, no C++ toolchain required,
while still exercising the real decode path that InstructionFinder depends on.
"""
import sqlite3
import struct
import zlib

# Tier 1 "common" record actions used here (see blob_iterator.py).
_FULL = 0x01

# One clock ("core_clk") with a period of 10 ticks/cycle.
CLOCK_ID = 1
CLOCK_NAME = "core_clk"
CLOCK_PERIOD = 10

# A scalar "Inst" struct (the most recently retired instruction) and a 4-deep
# contiguous queue of in-flight "Inst" structs (the ROB).
SCALAR_CID = 1
SCALAR_PATH = "top.retire.inst"
CONTAINER_CID = 2
CONTAINER_PATH = "top.rob.entries"
CONTAINER_CAPACITY = 4

HEARTBEAT = 3

# Fields, in declaration order, of the "Inst" struct: opcode (hex-formatted,
# unsigned so 0xdeadbeef-sized values fit), mnemonic (string), uid (plain int).
INST_FIELDS = [("opcode", "unsigned int", "hex"), ("mnemonic", "string", ""), ("uid", "int", "")]

# cycle -> (scalar Inst, [ROB Inst, ...]). Each cycle fully replaces both the
# scalar and the ROB contents so every tick's expected state is unambiguous
# (no carried-over values to reason about).
#
# Inst tuple: (opcode, mnemonic, uid)
CYCLES = {
    1: ((0xDEADBEEF, "addi", 1), [(0x1, "addi", 10), (0x2, "nop", 11)]),
    2: ((0x1, "addi", 2), [(0x2, "nop", 11), (0x3, "addi", 12)]),
    3: ((0x2, "nop", 3), [(0x3, "addi", 12), (0xDEADBEEF, "jal", 13)]),
    4: ((0xDEADBEEF, "subi", 4), [(0xDEADBEEF, "jal", 13)]),
    5: ((0x4, "addi", 5), []),
}


def _collect_strings():
    seen = []
    for scalar, rob in CYCLES.values():
        for inst in [scalar] + rob:
            mnemonic = inst[1]
            if mnemonic not in seen:
                seen.append(mnemonic)
    return {s: i + 1 for i, s in enumerate(seen)}  # StringID 0 is reserved for ""


def _pack_inst(inst, string_ids):
    opcode, mnemonic, uid = inst
    return struct.pack("I", opcode) + struct.pack("I", string_ids[mnemonic]) + struct.pack("i", uid)


def _pack_scalar_full(cid, inst, string_ids):
    return struct.pack("H", cid) + struct.pack("B", _FULL) + _pack_inst(inst, string_ids)


def _pack_container_full(cid, insts, string_ids):
    payload = struct.pack("H", len(insts))
    for inst in insts:
        payload += _pack_inst(inst, string_ids)
    return struct.pack("H", cid) + struct.pack("B", _FULL) + payload


def generate(db_path):
    string_ids = _collect_strings()

    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    cur.execute("CREATE TABLE CollectionGlobals (Heartbeat INTEGER)")
    cur.execute("CREATE TABLE Clocks (Id INTEGER PRIMARY KEY, Name TEXT, Period INTEGER, Numer INTEGER, Denom INTEGER)")
    cur.execute("CREATE TABLE CollectableTreeNodes (CID INTEGER, FullPath TEXT, ClockID INTEGER, TypeName TEXT, ShowInUI INTEGER)")
    cur.execute("CREATE TABLE DataTypeSchemas (Id INTEGER PRIMARY KEY, RootTypeName TEXT)")
    cur.execute("CREATE TABLE DataTypeNodes (Id INTEGER PRIMARY KEY, SchemaId INTEGER, Name TEXT, TypeName TEXT, FormatStr TEXT)")
    cur.execute("CREATE TABLE CollectedEnums (Id INTEGER PRIMARY KEY, EnumName TEXT, EnumIntTypeName TEXT)")
    cur.execute("CREATE TABLE EnumMembers (EnumID INTEGER, MemberName TEXT, MemberValueStr TEXT)")
    cur.execute("CREATE TABLE Timestamps (Id INTEGER PRIMARY KEY, Timestamp INTEGER UNIQUE)")
    cur.execute("CREATE TABLE CollectionRecords (TimestampID INTEGER, Records BLOB)")
    cur.execute("CREATE TABLE TimestampClocks (TimestampID INTEGER, ClockID INTEGER)")
    cur.execute("CREATE TABLE TinyStringIDs (StringValue TEXT, StringID INTEGER)")

    cur.execute("INSERT INTO CollectionGlobals (Heartbeat) VALUES (?)", (HEARTBEAT,))
    cur.execute("INSERT INTO Clocks VALUES (?, ?, ?, 0, 0)", (CLOCK_ID, CLOCK_NAME, CLOCK_PERIOD))

    cur.execute(
        "INSERT INTO CollectableTreeNodes VALUES (?, ?, ?, 'Inst', 1)",
        (SCALAR_CID, SCALAR_PATH, CLOCK_ID),
    )
    cur.execute(
        "INSERT INTO CollectableTreeNodes VALUES (?, ?, ?, ?, 1)",
        (CONTAINER_CID, CONTAINER_PATH, CLOCK_ID, f"Inst_contig_capacity{CONTAINER_CAPACITY}"),
    )

    cur.execute("INSERT INTO DataTypeSchemas (Id, RootTypeName) VALUES (1, 'Inst')")
    for name, type_name, format_str in INST_FIELDS:
        cur.execute(
            "INSERT INTO DataTypeNodes (SchemaId, Name, TypeName, FormatStr) VALUES (1, ?, ?, ?)",
            (name, type_name, format_str),
        )

    for mnemonic, string_id in string_ids.items():
        cur.execute("INSERT INTO TinyStringIDs VALUES (?, ?)", (mnemonic, string_id))

    for cycle, (scalar, rob) in sorted(CYCLES.items()):
        tick = cycle * CLOCK_PERIOD
        records = _pack_scalar_full(SCALAR_CID, scalar, string_ids) + _pack_container_full(CONTAINER_CID, rob, string_ids)
        blob = zlib.compress(records)

        cur.execute("INSERT INTO Timestamps (Id, Timestamp) VALUES (?, ?)", (cycle, tick))
        cur.execute("INSERT INTO CollectionRecords (TimestampID, Records) VALUES (?, ?)", (cycle, blob))
        cur.execute("INSERT INTO TimestampClocks (TimestampID, ClockID) VALUES (?, ?)", (cycle, CLOCK_ID))

    conn.commit()
    conn.close()
