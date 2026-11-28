"""Contract conformance: every response produced by the whole test suite must match
openapi.yaml (documented path, status, content type and JSON Schema).
Named test_zz_* so it runs after all other tests have recorded their responses."""
from scripts.check_contract import ContractValidator
from tests.conftest import RECORDED


def test_all_recorded_responses_conform_to_the_contract():
    v = ContractValidator.from_file()
    violations = [msg for rec in RECORDED for msg in v.check(*rec)]
    assert len(RECORDED) > 100, "expected the suite to exercise the API broadly"
    assert not violations, "\n".join(violations[:20])


def test_every_documented_operation_was_exercised():
    v = ContractValidator.from_file()
    for rec in RECORDED:
        v.check(*rec)
    assert v.operations() - v.exercised == set()


def test_validator_detects_violations():
    v = ContractValidator.from_file()
    assert v.check("GET", "/slots/s_1", 200, "application/json", b'{"id": 1}')          # wrong shape
    assert v.check("GET", "/slots/s_1", 418, "application/json", b"{}")                 # undocumented status
    assert v.check("GET", "/slots/s_1", 404, "text/html", b"<h1>")                      # wrong media type
    assert v.check("PUT", "/slots/s_1", 200, "application/json", b"{}")                 # undocumented method
    assert not v.check("GET", "/health/live", 200, "application/json", b'{"status": "ok"}')
