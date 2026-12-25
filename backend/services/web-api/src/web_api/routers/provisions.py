from typing import Annotated

from fastapi import APIRouter, HTTPException, Path
from sqlalchemy import select
from sqlmodel import col

from rag_core.documents.models import Act, Provision, to_provision_document
from rag_core.documents.schemas import ProvisionDocument
from web_api.deps import DbSessionDep

MAX_PG_INT4 = 2_147_483_647

router = APIRouter(prefix="/provisions")


@router.get("/{provision_id}", tags=["provisions"])
async def get_provision_by_id(
    provision_id: Annotated[int, Path(gt=0, le=MAX_PG_INT4)],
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
    try:
        return to_provision_document(provision, act)
    except ValueError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
