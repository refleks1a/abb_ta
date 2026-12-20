from fastapi import APIRouter, HTTPException, status

from abb_api.rag_client import RagClientDep, RagUnavailableError
from abb_contracts.snapshots import SnapshotList

router = APIRouter(tags=["snapshots"])


@router.get("/snapshots")
async def list_snapshots(rag: RagClientDep) -> SnapshotList:
    """Snapshots the browser can pin a new conversation to. Owned by the RAG service."""
    try:
        return await rag.list_snapshots()
    except RagUnavailableError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "The RAG service is unavailable.") from exc
