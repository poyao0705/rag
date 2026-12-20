import re
from typing import Literal

from pydantic import BaseModel, ConfigDict

SectionType = Literal["article", "annex", "recital"]


def build_eli_id(section_type: SectionType, number: str | int) -> str:
    cleaned = str(number).strip()
    if section_type == "article":
        cleaned = re.sub(
            r"^(?:article(?:\s+|$)|art_)", "", cleaned, flags=re.IGNORECASE
        )
        if not cleaned:
            raise ValueError("Article number must not be empty (e.g. '50' or '75a').")
        return f"art_{cleaned.lower()}"
    if section_type == "annex":
        cleaned = re.sub(
            r"^(?:annex(?:\s+|$)|anx_)", "", cleaned, flags=re.IGNORECASE
        )
        if not cleaned:
            raise ValueError("Annex number must not be empty (e.g. 'III').")
        return f"anx_{cleaned.upper()}"
    if section_type == "recital":
        cleaned = re.sub(
            r"^(?:recital(?:\s+|$)|rct_)", "", cleaned, flags=re.IGNORECASE
        )
        try:
            recital_num = int(cleaned)
        except ValueError as exc:
            raise ValueError(
                f"Invalid recital number {number!r}; expected a positive integer (e.g. '7')."
            ) from exc
        if recital_num <= 0:
            raise ValueError(
                f"Invalid recital number {number!r}; expected a positive integer (e.g. '7')."
            )
        return f"rct_{recital_num}"
    raise ValueError(f"Unsupported section_type {section_type!r}.")


class Citation(BaseModel):
    model_config = ConfigDict(frozen=True)

    provision_id: int
    document_version: str
    section_type: str
    article_number: str | None = None
    annex_number: str | None = None
    recital_number: int | None = None
    chapter_number: str | None = None
    title: str
    src_url: str

    @property
    def eli_id(self) -> str:
        if self.section_type == "article" and self.article_number is not None:
            return build_eli_id("article", self.article_number)
        if self.section_type == "annex" and self.annex_number is not None:
            return build_eli_id("annex", self.annex_number)
        if self.section_type == "recital" and self.recital_number is not None:
            return build_eli_id("recital", self.recital_number)
        raise ValueError(
            f"Cannot build eli_id for section_type={self.section_type!r} with missing number."
        )


class ProvisionDocument(BaseModel):
    model_config = ConfigDict(frozen=True)

    eli_id: str
    content: str
    chapter_title: str | None = None
    section_number: str | None = None
    section_title: str | None = None
    citation: Citation
