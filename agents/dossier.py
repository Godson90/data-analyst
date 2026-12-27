"""Dossier data model. Status is assigned by code and the Critic, never by drafting agents."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator

SECTION_NAMES = (
    "Summary",
    "Payments",
    "Invoice examination",
    "Vendor profile",
    "Open questions / suggested procedures",
)


class Citation(BaseModel):
    source_type: Literal["payment", "vendor", "employee_match", "exclusion", "document", "finding"]
    source_id: str
    page: int | None = None
    quote: str | None = None


class Claim(BaseModel):
    id: str
    text: str
    citations: list[Citation] = Field(default_factory=list)
    status: Literal["supported", "unsupported", "removed"] = "unsupported"
    critic_note: str | None = None
    checked: bool = False  # passed the deterministic citation check

    @model_validator(mode="after")
    def _supported_requires_checked(self) -> Claim:
        if self.status == "supported" and not self.checked:
            raise ValueError("a claim cannot be supported unless it passed the citation check")
        return self


class Section(BaseModel):
    name: str
    claims: list[Claim] = Field(default_factory=list)
    placeholder: str | None = None


class Dossier(BaseModel):
    case_id: str
    run_id: str
    sections: list[Section]
    workpaper_md: str


def claims_schema() -> dict:
    """JSON Schema drafting agents fill. It has no status field."""
    citation = {
        "type": "object",
        "properties": {
            "source_type": {
                "type": "string",
                "enum": ["payment", "vendor", "employee_match", "exclusion", "document", "finding"],
            },
            "source_id": {"type": "string"},
            "page": {"type": ["integer", "null"]},
            "quote": {"type": ["string", "null"]},
        },
        "required": ["source_type", "source_id", "page", "quote"],
        "additionalProperties": False,
    }
    item = {
        "type": "object",
        "properties": {
            "id": {"type": "string"},
            "section": {"type": "string", "enum": list(SECTION_NAMES)},
            "text": {"type": "string"},
            "citations": {"type": "array", "items": citation},
        },
        "required": ["id", "section", "text", "citations"],
        "additionalProperties": False,
    }
    return {
        "type": "object",
        "properties": {"claims": {"type": "array", "items": item}},
        "required": ["claims"],
        "additionalProperties": False,
    }
