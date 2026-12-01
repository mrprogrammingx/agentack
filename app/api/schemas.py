"""Upload body schema. Strict: no type coercion, unknown fields rejected."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError


class UploadFileIn(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    path: str
    content: str
    encoding: Literal["utf8", "base64"] = "utf8"


class UploadIn(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    files: list[UploadFileIn]


class RenameIn(BaseModel):
    """PATCH /v1/sites/{id}: the site's new name (app/names.py checks it)."""

    model_config = ConfigDict(extra="forbid", strict=True)

    name: str = Field(max_length=200)


class CreateIn(UploadIn):
    """POST /v1/sites: the files, and the site's name if the caller chooses one (app/names.py
    checks it; null or empty: the server picks). PUT takes UploadIn, so it refuses "name"."""

    name: str | None = Field(default=None, max_length=200)


def describe(exc: ValidationError) -> str:
    """First validation error as "loc: msg", e.g. "files.0.encoding: Input should be ..."."""
    errors = exc.errors(include_url=False, include_input=False)
    if not errors:
        return "invalid upload"
    first = errors[0]
    loc = ".".join(str(part) for part in first["loc"])
    return f"{loc}: {first['msg']}" if loc else first["msg"]
