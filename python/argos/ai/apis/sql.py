# Read-only SQL access for Argos AI agents.
import os, sqlite3


class ReadonlySQL:
    """Run SELECT queries against an existing SQLite database file.

    Read-only access is enforced in three independent layers:
      1. The file is opened with SQLite's read-only mode (mode=ro).
      2. PRAGMA query_only is turned on.
      3. A sqlite3 authorizer only permits SELECT statements (reading
         columns and calling functions); everything else (INSERT, UPDATE,
         DELETE, DDL, ATTACH, PRAGMA, transactions, ...) is rejected.

    Disallowed statements raise PermissionError. Results are plain
    dicts/lists/primitives so they can be serialized into AI tool responses.
    """

    __ALLOWED_ACTIONS = frozenset(
        {
            sqlite3.SQLITE_SELECT,
            sqlite3.SQLITE_READ,
            sqlite3.SQLITE_FUNCTION,
            sqlite3.SQLITE_RECURSIVE,
        }
    )

    def __init__(self, db_file):
        assert isinstance(db_file, str)
        if not os.path.isfile(db_file):
            raise ValueError(f"Database file does not exist: {db_file}")

        # Percent-encode characters with special meaning in a SQLite URI.
        path = os.path.abspath(db_file)
        for ch, enc in (("%", "%25"), ("?", "%3f"), ("#", "%23")):
            path = path.replace(ch, enc)

        self.__conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        self.__conn.execute("PRAGMA query_only = ON")
        self.__conn.set_authorizer(self.__authorize)

    @staticmethod
    def __authorize(action, arg1, arg2, db_name, trigger):
        if action in ReadonlySQL.__ALLOWED_ACTIONS:
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    def execute_readonly_sql(self, sql, params=()):
        """Execute a single read-only statement and return the rows as a list
        of dicts keyed by column name."""
        try:
            cur = self.__conn.execute(sql, params)
        except sqlite3.DatabaseError as e:
            if any(s in str(e) for s in ("not authorized", "authorization denied", "readonly")):
                raise PermissionError(f"Only read-only queries are allowed: {e}") from e
            raise
        if cur.description is None:
            return []
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]

    def close(self):
        self.__conn.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
