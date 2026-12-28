"""Admin endpoints for the model kill switch (S4)."""

from fastapi import FastAPI
from pydantic import BaseModel, field_validator

from agents.kill_switch import model_calls_enabled, set_model_calls
from api.auth import Role
from api.text import validate_reason

TARGET = "model-calls"
WRITE_ROLES = frozenset({Role.admin})
READ_ROLES = frozenset({Role.admin, Role.supervisor})


class ModelCallsBody(BaseModel):
    enabled: bool
    reason: str

    _valid_reason = field_validator("reason")(validate_reason)


def register(app: FastAPI, *, pool, audit, caller, respond, forbidden, no_pool, internal_error):
    """Add the routes. ``caller`` is the authenticated-principal dependency type; the
    other helpers are create_app's audited-response closures."""

    @app.get("/admin/model-calls")
    def read_model_calls(p: caller):
        if not p.roles & READ_ROLES:
            return forbidden(p, "read_model_calls", TARGET)
        if pool is None:
            return no_pool(p, "read_model_calls", TARGET)
        enabled, reason = model_calls_enabled(pool)
        return respond(p, "read_model_calls", TARGET, 200, {"enabled": enabled, "reason": reason})

    @app.post("/admin/model-calls")
    def change_model_calls(body: ModelCallsBody, p: caller):
        if not p.roles & WRITE_ROLES:
            return forbidden(p, "set_model_calls", TARGET)
        if pool is None:
            return no_pool(p, "set_model_calls", TARGET)
        try:
            set_model_calls(pool, audit, enabled=body.enabled, actor=p.user_id,
                            reason=body.reason)
        except Exception:  # noqa: BLE001 - row and audit record roll back together
            return internal_error()
        return respond(p, "set_model_calls", TARGET, 200,
                       {"enabled": body.enabled, "reason": body.reason})
