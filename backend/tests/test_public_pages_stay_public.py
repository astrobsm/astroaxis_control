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

# The pages reached by a URL token, and the only shell they may share.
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
    path = SRC / name
    assert path.exists(), f"{name} is missing -- was it renamed?"
    text = _code_only(path.read_text(encoding="utf-8"))

    for banned in FORBIDDEN:
        assert banned not in text, (
            f"{name} refers to {banned!r}. These pages are shown to people "
            "with no account, and the token in the URL is the whole "
            "credential. Reaching the signed-in app's client or its stored "
            "token from here lets a page meant for an applicant call "
            "authenticated endpoints.")


@pytest.mark.parametrize("name", PUBLIC_PAGES)
def test_a_public_page_imports_only_react_and_its_own_shell(name):
    text = (SRC / name).read_text(encoding="utf-8")
    sources = re.findall(r"""^import\s[\s\S]*?from\s+['"]([^'"]+)['"]""",
                         text, re.M)
    allowed = {"react", "./ui/publicKit", "../config"}
    unexpected = [s for s in sources if s not in allowed]
    assert not unexpected, (
        f"{name} imports {unexpected}. Only React, the public shell and the "
        "API base URL are allowed: every other module in src/ is written for "
        "a signed-in user and may pull the authenticated client in behind it."
    )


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
