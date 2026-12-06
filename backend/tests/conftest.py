"""Keep historical API contract tests on ownerless fixture data.

The D2 security suite uses real registration and sessions without this override.
"""

import pytest
from fastapi import Depends

from app.core.auth import authenticated_db
from app.core.database import get_db
from app.main import app


@pytest.fixture(autouse=True)
def historical_api_identity(request):
    if request.module.__name__.startswith("test_phase_d2"):
        yield
        return

    def legacy_fixture_identity(db=Depends(get_db)):
        db.info["owner_id"] = None
        return db

    app.dependency_overrides[authenticated_db] = legacy_fixture_identity
    try:
        yield
    finally:
        app.dependency_overrides.pop(authenticated_db, None)
