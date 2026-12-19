from pydantic import BaseModel, ConfigDict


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
