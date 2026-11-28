"""Architecture test: the domain layer must not import web or database code."""
from pathlib import Path

FORBIDDEN = ("fastapi", "starlette", "sqlalchemy", "pydantic", "jwt", "alembic", "requests", "httpx",
             "app.interface", "app.data")
APP = Path(__file__).resolve().parent.parent / "app"


def _imports(path):
    for line in path.read_text().splitlines():
        s = line.strip()
        if s.startswith(("import ", "from ")):
            yield s.split()[1]


def test_domain_has_no_framework_imports():
    offenders = [f"{p.name}: {m}" for p in (APP / "domain").glob("*.py")
                 for m in _imports(p) if any(m == b or m.startswith(b + ".") for b in FORBIDDEN)]
    assert not offenders, offenders


def test_routes_do_not_import_the_data_layer():
    mods = list(_imports(APP / "interface" / "routes.py"))
    assert not any(m.startswith(("app.data", "sqlalchemy")) for m in mods), mods


def test_mock_provider_shares_no_code_with_lockin():
    """The notification provider plays a service we do NOT own."""
    mock = APP.parent / "mock_notifier" / "app.py"
    assert not [m for m in _imports(mock) if m == "app" or m.startswith("app.")]
