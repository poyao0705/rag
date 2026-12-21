from fastapi import APIRouter

from . import chats

router = APIRouter(prefix="/api")
router.include_router(chats.router)
