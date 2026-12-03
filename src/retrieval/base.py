"""Retriever interface. The MCP tools and API depend only on this; the keyword implementation can be swapped
for (or combined with) semantic search later without changing their contracts."""

from dataclasses import asdict, dataclass
from typing import Protocol


@dataclass(frozen=True)
class Passage:
    document_id: str
    filename: str
    page: int
    doc_type: str
    snippet: str
    score: float
    supplier_id: str | None = None
    contract_id: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


class Retriever(Protocol):
    def search(self, conn, query: str, k: int, doc_type: str | None = None,
               supplier_id: str | None = None) -> list[Passage]: ...


def make_retriever(name: str) -> Retriever:
    from retrieval.keyword import KeywordRetriever

    available = {"keyword": KeywordRetriever}
    if name not in available:
        raise ValueError(f"unknown retriever {name!r} (available: {sorted(available)})")
    return available[name]()
