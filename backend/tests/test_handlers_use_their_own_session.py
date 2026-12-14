"""A route handler may only use the session parameter it actually declares.

THE BUG THIS EXISTS TO PREVENT
------------------------------
Most modules in this app name their database dependency `session`.
`app/api/auth.py` names it `db`. A helper call added to both sign-in
routes was written the usual way:

    "transaction_pin": await _pin_prompt(session, user),

`session` is not defined anywhere in `login` or `login_phone`, so every
sign-in -- email and phone, every role -- died with

    NameError: name 'session' is not defined

which FastAPI turned into a bare 500. The browser showed
"Unexpected token 'I', \"Internal S\"... is not valid JSON", which says
nothing about the cause, and NOBODY COULD LOG IN AT ALL.

Nothing else caught it. The module imports cleanly, the app starts, the
route registers, `/api/health` answers 200, and every other endpoint
returns its normal 401 -- so a deploy check that probes routes reports a
perfectly healthy system. The helper it calls was even written to swallow
its own exceptions precisely so that it could never fail a login; that
guard never ran, because the name blew up while evaluating the ARGUMENT,
before the call was made.

The narrow rule here catches exactly that: if a handler is going to pass
a database session to something, it has to pass the one it was given.

This test needs no database and runs in milliseconds.
"""
from __future__ import annotations

import ast
import pathlib

APP_ROOT = pathlib.Path(__file__).resolve().parents[1] / "app"

# The names this codebase gives a database session. A handler that uses one
# of these without declaring it is reaching for a variable that does not
# exist -- there is no module-level session to fall back on, by design.
SESSION_NAMES = {"session", "db"}


FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef)


def _bound_names(fn: ast.AST) -> set[str]:
    """Every name this function itself brings into being: its arguments,
    and anything it assigns, imports, unpacks, catches or walruses."""
    bound: set[str] = set()
    args = fn.args
    for a in (list(args.posonlyargs) + list(args.args) + list(args.kwonlyargs)):
        bound.add(a.arg)
    if args.vararg:
        bound.add(args.vararg.arg)
    if args.kwarg:
        bound.add(args.kwarg.arg)

    for node in ast.walk(fn):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store,
                                                                ast.Del)):
            bound.add(node.id)
        elif isinstance(node, ast.arg):
            bound.add(node.arg)          # a nested def or lambda
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                bound.add((alias.asname or alias.name).split(".")[0])
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bound.add(node.name)
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                if isinstance(item.optional_vars, ast.Name):
                    bound.add(item.optional_vars.id)
    return bound


def _loads_outside_nested(fn) -> list[ast.Name]:
    """Name loads belonging to THIS function, not to one nested in it.

    A nested helper is checked separately, with the enclosing scope added
    -- otherwise every closure over `session` reads as a missing name.
    `services/payments.py::apply_webhook` and
    `services/staff_engagement.py` both do this legitimately.
    """
    out: list[ast.Name] = []

    def walk(node):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, FUNCS):
                continue                 # scanned on its own, with more scope
            if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Load):
                out.append(child)
            walk(child)

    # The decorators and default values belong to the ENCLOSING scope, so
    # only the body is walked here.
    for stmt in fn.body:
        if isinstance(stmt, FUNCS):
            continue
        walk(stmt)
    return out


def _scan(node, scope: set[str], path: str, found: list) -> None:
    """Walk the function tree, carrying each scope down into the next."""
    for fn in _child_funcs(node):
        inner = scope | _bound_names(fn)
        for name in _loads_outside_nested(fn):
            if name.id in SESSION_NAMES and name.id not in inner:
                found.append((path, fn.name, name.id, name.lineno))
        _scan(fn, inner, path, found)


def _child_funcs(node):
    """Functions defined directly inside this node, at any statement depth
    (inside an `if`, a `try`, a `with`) but not inside another function."""
    out = []

    def walk(n):
        for child in ast.iter_child_nodes(n):
            if isinstance(child, FUNCS):
                out.append(child)
            else:
                walk(child)

    walk(node)
    return out


def _offenders() -> list[tuple[str, str, str, int]]:
    """(file, function, name, line) for each session name used but not bound."""
    found: list[tuple[str, str, str, int]] = []
    for path in sorted(APP_ROOT.rglob("*.py")):
        # utf-8-sig: at least one module in this tree (app/api/logistics.py)
        # was saved with a byte-order mark, which ast.parse rejects outright
        # as "invalid non-printable character U+FEFF".
        tree = ast.parse(path.read_text(encoding="utf-8-sig"),
                         filename=str(path))

        # Module-level session names would make this legal; there are none
        # today, and if one is ever added this check should be revisited
        # rather than silently weakened.
        module_level: set[str] = set()
        for node in tree.body:
            if isinstance(node, ast.Assign):
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        module_level.add(t.id)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    module_level.add((alias.asname or alias.name).split(".")[0])

        rel = path.relative_to(APP_ROOT.parent).as_posix()
        _scan(tree, module_level, rel, found)
    return found


def test_a_handler_never_uses_a_session_it_was_not_given():
    """`session` in a function whose parameter is `db` is a 500 at sign-in."""
    bad = _offenders()
    assert not bad, (
        "these functions use a database session they never declared -- "
        "each one is a NameError the moment the line is reached, and the "
        "user sees only 'Internal Server Error':\n"
        + "\n".join(f"  {f}:{line}  {fn}() uses '{name}'"
                    for f, fn, name, line in bad))


def test_the_check_would_have_caught_the_sign_in_outage():
    """A guard nobody has seen fail is a guard nobody should trust."""
    source = (
        "async def login(credentials, db=None):\n"
        "    return {'transaction_pin': await _pin_prompt(session, user)}\n"
    )
    tree = ast.parse(source)
    fn = tree.body[0]
    bound = _bound_names(fn)
    assert "db" in bound and "session" not in bound
    used = {n.id for n in ast.walk(fn)
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    assert "session" in used - bound, (
        "the check no longer detects the exact bug it was written for")
