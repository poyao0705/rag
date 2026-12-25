from fastapi import APIRouter

from . import chats, provisions

router = APIRouter(prefix="/api")
router.include_router(chats.router)
router.include_router(provisions.router)
