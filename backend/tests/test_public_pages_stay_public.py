"""The token-credentialed pages must not be able to reach the signed-in app.

WHY THIS IS A TEST AND NOT A COMMENT
------------------------------------
/apply, /candidate and /onboarding are rendered before App.js reaches its
auth gate, by people who have no account here. They work because the long
random token in the URL IS the credential.

The failure mode is quiet. Somebody adding a feature to one of these pages
reaches for `authedFetch` because that is what every other screen in this
codebase uses, the import resolves, the build passes, and a page meant for
an applicant can now call authenticated endpoints with the staff token of
whoever happens to be signed in on that device. Nothing goes red. A comment
saying "do not do this" is read by people who are already not doing it.

So the rule is checked: these files import nothing from utils/api, touch no
token in storage, and send no Authorization header. The whole-build check at
the bottom goes further and reads the compiled chunks, because an import
added three modules deep would satisfy a per-file scan and still ship.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

# The pages reached by a URL token. These are the ROOTS: the checks below
# follow every relative import out of them and apply the same rules to
# whatever they reach, however deep. A file does not have to be listed
# here to be covered, and adding an import is not a way around the guard.
PUBLIC_PAGES = (
    "ApplyPage.js",
    "CandidatePage.js",
    "OnboardPage.js",
    "ui/publicKit.js",
)

FORBIDDEN = (
    # The authenticated fetch client and everything that hands out a token.
    "utils/api",
    "authedFetch",
    "openAuthed",
    "access_token",
    "Authorization",
    "localStorage",
    "sessionStorage",
)


def _src():
    for base in Path(__file__).resolve().parents:
        candidate = base / "frontend" / "src"
        if (candidate / "App.js").exists():
            return candidate
    return None


SRC = _src()
pytestmark = pytest.mark.skipif(
    SRC is None, reason="frontend sources are not present here")


def _imports(text: str) -> list[str]:
    """Every module specifier imported by a file, in source order."""
    return re.findall(r"""^import\s[\s\S]*?from\s+['"]([^'"]+)['"]""",
                      text, re.M)


def _resolve(spec: str, origin: Path) -> Path | None:
    """Where a relative import lands, or None if it is a bare package.

    Mirrors what the bundler does for the only two forms this codebase
    uses: an explicit `.js`, or a bare name resolved to `<name>.js`.
    """
    if not spec.startswith("."):
        return None
    target = (origin.parent / spec).resolve()
    for candidate in (target, target.with_suffix(".js"),
                      target / "index.js"):
        if candidate.is_file():
            return candidate
    return None


def _reachable(name: str) -> dict[str, Path]:
    """Every file a public page pulls in, transitively, including itself.

    The closure, not the page. The guard's own docstring says a per-file
    scan passes if the import is three modules deep -- so the scan follows
    the imports rather than trusting a list of names.
    """
    root = (SRC / name).resolve()
    seen: dict[str, Path] = {}
    queue = [root]
    while queue:
        path = queue.pop()
        key = path.relative_to(SRC).as_posix()
        if key in seen:
            continue
        seen[key] = path
        text = path.read_text(encoding="utf-8")
        for spec in _imports(text):
            found = _resolve(spec, path)
            if found is not None and SRC in found.parents:
                queue.append(found)
    return seen


def _code_only(text: str) -> str:
    """Drop comments before scanning.

    The first version of this test failed on publicKit.js -- for the comment
    that explains the rule ("sends no Authorization header"). A guard that
    fires on the prose documenting it is a guard people delete.
    """
    text = re.sub(r"/\*[\s\S]*?\*/", "", text)
    return re.sub(r"^\s*//.*$", "", text, flags=re.M)


@pytest.mark.parametrize("name", PUBLIC_PAGES)
def test_a_public_page_cannot_reach_the_authenticated_client(name):
    """Checked over everything the page imports, however deep.

    A page that imports a helper which imports the authenticated client is
    a page that can call authenticated endpoints. Scanning only the page
    would pass it.
    """
    assert (SRC / name).exists(), f"{name} is missing -- was it renamed?"

    for key, path in sorted(_reachable(name).items()):
        text = _code_only(path.read_text(encoding="utf-8"))
        for banned in FORBIDDEN:
            assert banned not in text, (
                f"{name} reaches {key}, which refers to {banned!r}. These "
                "pages are shown to people with no account, and the token "
                "in the URL is the whole credential. Reaching the signed-in "
                "app's client or its stored token from here -- directly or "
                "through anything it imports -- lets a page meant for an "
                "applicant call authenticated endpoints.")


@pytest.mark.parametrize("name", PUBLIC_PAGES)
def test_a_public_page_brings_in_no_third_party_package(name):
    """React is the only package these pages and their helpers may use.

    A relative import is allowed because the check above follows it and
    applies the same rules to what it finds. A PACKAGE is not: node_modules
    is not scanned, so a charting library or an HTTP client pulled in here
    is code nobody in this repository has read sitting on a page whose
    whole credential is in the URL.
    """
    for key, path in sorted(_reachable(name).items()):
        text = path.read_text(encoding="utf-8")
        packages = [spec for spec in _imports(text)
                    if not spec.startswith(".")]
        unexpected = [p for p in packages if p != "react"]
        assert not unexpected, (
            f"{name} reaches {key}, which imports the package(s) "
            f"{unexpected}. Only React is allowed on a public page or in "
            "anything one imports.")


@pytest.mark.parametrize("name", PUBLIC_PAGES)
def test_a_public_page_stays_a_small_readable_set_of_files(name):
    """What the closure covers, written down where a reader will see it.

    Not a style rule. The two checks above are only as good as the set of
    files they walk, and that set is invisible -- it is computed. If a page
    quietly grows to pull in thirty modules, the guard still passes while
    nobody can any longer say what an applicant's page is made of. The
    bound is loose on purpose; it is a tripwire, not a budget.
    """
    reached = _reachable(name)
    assert len(reached) <= 12, (
        f"{name} now reaches {len(reached)} files: "
        f"{sorted(reached)}. That is more than anybody checks by hand. "
        "Either this page has taken on work that belongs behind the login, "
        "or the set has grown honestly and this number should be raised "
        "deliberately rather than by accident.")


def test_the_public_pages_are_routed_before_the_auth_gate():
    """A public page behind the gate shows an applicant a staff login."""
    app = (SRC / "App.js").read_text(encoding="utf-8")
    # The GATE is the one that renders Login, not the `if (!isAuthenticated)
    # return;` guards inside the polling effects, which appear much earlier.
    gate = app.index("return <Login")
    for prefix in ("'/apply/'", "'/candidate/'", "'/onboarding/'"):
        assert prefix in app, f"{prefix} is not routed in App.js at all"
        assert app.index(prefix) < gate, (
            f"{prefix} is routed AFTER the auth gate, so the person opening "
            "it is shown a staff login screen -- a door that does not open "
            "for them.")


def test_the_built_bundle_keeps_them_apart():
    """Read the compiled chunks, not just the sources.

    A per-file scan passes if the import is three modules deep. This reads
    what is actually served: the chunk carrying the public pages must not
    carry the token-reading code.
    """
    build = SRC.parent / "build" / "static" / "js"
    if not build.exists():
        pytest.skip("no build present -- run the frontend build first")

    # The fee notice appears on all three public pages and nowhere in the
    # back office, so it identifies their chunks without hard-coding a hash.
    marker = "does not charge any fee"
    chunks = [p for p in build.glob("*.js")
              if marker in p.read_text(encoding="utf-8", errors="ignore")]
    if not chunks:
        pytest.skip("build predates the recruitment pages")

    for chunk in chunks:
        body = chunk.read_text(encoding="utf-8", errors="ignore")
        for banned in ("access_token", "authedFetch"):
            assert banned not in body, (
                f"{chunk.name} serves a public recruitment page AND contains "
                f"{banned!r}. Something imported the authenticated client "
                "into the public chunk.")
