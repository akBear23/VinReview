"""Module rules a reviewer would otherwise have to remember. See CLAUDE.md."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SOURCES = [
    path
    for package in ("config", "core", "mail", "web")
    for path in (ROOT / package).rglob("*.py")
    if "migrations" not in path.parts
]


def files_with(pattern: str) -> set[str]:
    return {
        str(path.relative_to(ROOT)) for path in SOURCES if re.search(pattern, path.read_text(), re.MULTILINE)
    }


@pytest.mark.parametrize(
    "pattern, allowed",
    [
        (r"PDF_ROOT", {"config/settings.py", "core/actions.py", "core/gate.py"}),
        (r"AccessLog\b", {"core/models.py", "core/gate.py", "core/admin.py"}),
        (r"\balias\b.*Reviewer|Reviewer.*\balias\b", {"core/gate.py"}),
        (r"\bopen\(\"rb\"\)", {"core/gate.py"}),
    ],
)
def test_only_these_files_may(pattern, allowed):
    found = files_with(pattern)
    assert found and found <= allowed


def test_core_does_not_import_web_or_mail():
    importers = files_with(r"^\s*(from|import) (web|mail)\b")
    assert importers and not {name for name in importers if name.startswith("core/")}
    assert not {name for name in files_with(r"^\s*(from|import) web\b") if name.startswith("mail/")}


def test_nothing_loads_from_another_site():
    pages = [*(ROOT / "web/templates").rglob("*.html"), *(ROOT / "web/static").glob("[cj]s*/*")]
    assert pages and not [
        p.name for p in pages if re.search(r"(src|href)=\"https?://|url\(.?https?:", p.read_text())
    ]
