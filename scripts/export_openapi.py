"""Write the live OpenAPI 3.1 contract to openapi.yaml.

    python scripts/export_openapi.py            # (re)generate openapi.yaml
    python scripts/export_openapi.py --check    # fail if openapi.yaml is out of date
"""
import os
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("JWT_SECRET", "export-only-not-a-real-secret")

from app.main import app  # noqa: E402

TARGET = Path(__file__).resolve().parent.parent / "openapi.yaml"
rendered = yaml.safe_dump(app.openapi(), sort_keys=False, allow_unicode=True)

if "--check" in sys.argv:
    if not TARGET.exists() or TARGET.read_text() != rendered:
        sys.exit("openapi.yaml is out of date - run: python scripts/export_openapi.py")
    print("openapi.yaml is up to date")
else:
    TARGET.write_text(rendered)
    print(f"Wrote {TARGET} (OpenAPI {app.openapi()['openapi']})")
