from fastapi import APIRouter

router = APIRouter(prefix="/chats")


@router.get("", tags=["chats"])
def main():
    return {"message": "Hello, World!"}
