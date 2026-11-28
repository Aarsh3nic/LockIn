"""Make the generated contract describe what the service ACTUALLY returns.

FastAPI's defaults advertise its own 422 body (`HTTPValidationError`), but this service
answers every error with RFC 9457 problem+json (app/interface/errors.py). We also document
the generic 500 problem every operation can return. The conformance check
(scripts/check_contract.py) would flag any mismatch between this contract and real responses.
"""
from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi

PROBLEM_REF = {"$ref": "#/components/schemas/ProblemDetails"}
PROBLEM_CONTENT = {"application/problem+json": {"schema": PROBLEM_REF}}


def install(app: FastAPI) -> None:
    def custom_openapi() -> dict:
        if app.openapi_schema:
            return app.openapi_schema
        spec = get_openapi(title=app.title, version=app.version, description=app.description,
                           routes=app.routes, tags=app.openapi_tags)
        for path_item in spec.get("paths", {}).values():
            for op in path_item.values():
                responses = op.setdefault("responses", {})
                r422 = responses.get("422")
                if r422 and "HTTPValidationError" in str(r422):
                    responses["422"] = {"description": "Validation error (problem+json, code "
                                                       "validation_error, with an errors list)",
                                        "content": PROBLEM_CONTENT}
                responses.setdefault("500", {"description": "Unexpected error (internal_error); "
                                                            "never includes a stack trace",
                                             "content": PROBLEM_CONTENT})
        schemas = spec.get("components", {}).get("schemas", {})
        for unused in ("HTTPValidationError", "ValidationError"):
            schemas.pop(unused, None)
        app.openapi_schema = spec
        return spec

    app.openapi = custom_openapi
