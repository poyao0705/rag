from typing import Annotated

from fastapi import APIRouter, HTTPException, Path
from sqlalchemy import select
from sqlmodel import col

from rag_core.documents.models import Act, Provision
from rag_core.documents.schemas import Citation, ProvisionDocument, parse_section_type
from web_api.deps import DbSessionDep

router = APIRouter(prefix="/provisions")


@router.get("/{provision_id}", tags=["provisions"])
async def get_provision_by_id(
    provision_id: Annotated[int, Path(gt=0)],
    db_session: DbSessionDep,
) -> ProvisionDocument:
    row = (
        await db_session.execute(
            select(Provision, Act)
            .join(Act, col(Provision.act_id) == col(Act.id))
            .where(col(Provision.id) == provision_id)
        )
    ).first()
    if row is None:
        raise HTTPException(
            status_code=404, detail=f"Provision {provision_id} not found."
        )

    provision, act = row
    if provision.id is None:
        raise HTTPException(
            status_code=500, detail=f"Provision {provision_id} is missing an id."
        )

    return ProvisionDocument(
        eli_id=provision.eli_id,
        content=provision.content,
        chapter_title=provision.chapter_title,
        section_number=provision.section_number,
        section_title=provision.section_title,
        citation=Citation(
            provision_id=provision.id,
            document_version=act.version,
            section_type=parse_section_type(provision.section_type),
            article_number=provision.article_number,
            annex_number=provision.annex_number,
            recital_number=provision.recital_number,
            chapter_number=provision.chapter_number,
            title=provision.title,
            src_url=act.src_url,
        ),
    )
