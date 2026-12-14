"""Apply a real migration file to a test connection, without alembic.

WHY NOT JUST IMPORT ALEMBIC
---------------------------
`backend/alembic/` is a directory in this repository, and it has no
__init__.py. Running pytest from `backend/` therefore makes `import alembic`
resolve to THAT directory as a namespace package, which shadows the
installed library. `alembic.runtime.migration` then fails with
"No module named 'alembic.runtime'", every database fixture errors at setup,
and the whole DB half of the suite reports errors rather than results --
which looks exactly like a broken database and is nothing of the kind.

WHY THE LEADING UNDERSCORE IN THE FILENAME
------------------------------------------
pytest puts tests/ on sys.path, and `backend/migrations/` is a real
directory holding this project's ddl.sql. A helper called
tests/migrations.py would therefore shadow it, or be shadowed by it,
depending on path order -- the same class of bug this file exists to work
around. _migrations.py collides with nothing.

WHY A STUB IS ENOUGH
--------------------
Every migration in this project does the same two things:

    from alembic import op
    conn = op.get_bind()

and then runs raw SQL on that connection. `op.get_bind()` is the only piece
of alembic they touch. So this installs a stub `alembic` module whose `op`
hands back the connection under test, and executes the migration file
itself.

That matters: the test runs the ACTUAL migration, the one the deploy will
run, rather than a copy of its SQL pasted into a fixture. A copy drifts, and
the day it drifts is the day the test stops testing the deploy.
"""
from __future__ import annotations

import sys
import types
import uuid
from pathlib import Path

VERSIONS = Path(__file__).resolve().parents[1] / "alembic" / "versions"


def apply_migration(conn, filename: str, *, direction: str = "upgrade"):
    """Run `upgrade()` (or `downgrade()`) from a migration file on `conn`.

    `conn` is a synchronous SQLAlchemy Connection. From an async test, get
    one with:

        async with engine.begin() as c:
            await c.run_sync(lambda sync: apply_migration(sync, NAME))
    """
    path = VERSIONS / filename
    if not path.exists():
        raise FileNotFoundError(f"No migration named {filename}")

    stub = types.ModuleType("alembic")
    stub.op = types.SimpleNamespace(get_bind=lambda: conn)

    had_alembic = "alembic" in sys.modules
    saved = sys.modules.get("alembic")
    sys.modules["alembic"] = stub
    try:
        module = types.ModuleType(f"mig_{uuid.uuid4().hex[:8]}")
        module.__file__ = str(path)
        exec(compile(path.read_text(encoding="utf-8"), str(path), "exec"),
             module.__dict__)
        getattr(module, direction)()
    finally:
        if had_alembic:
            sys.modules["alembic"] = saved
        else:
            sys.modules.pop("alembic", None)
