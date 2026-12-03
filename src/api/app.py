"""HTTP API: thin wrappers over the same service layer as the MCP server (same tokens, scopes, tenant isolation,
audit and error envelope). Run: uv run python -m api.app  (or: uvicorn api.app:create_app --factory)

Authorization: Bearer <token> on every /v1 route. /health needs no token and returns no tenant data."""

import argparse
import logging
from datetime import date, datetime
from typing import Annotated, Literal

import psycopg
import uvicorn
from fastapi import Depends, FastAPI, Path, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from ingest.errors import CODES as INGEST_CODES
from ingest.registry import parsers
from logs import setup_logging
from services import ingest as ingest_svc
from services import queries as q
from services.auth import Principal, resolve
from services.db import connect
from services.runtime import AppError, Runtime, Services
from settings import Settings

VERSION = "0.2.0"
log = logging.getLogger("api")
STATUS = {"NOT_FOUND": 404, "FORBIDDEN": 403, "UNAUTHENTICATED": 401, "VALIDATION_ERROR": 422, "RATE_LIMITED": 429,
          "UPSTREAM_UNAVAILABLE": 503, "CONFLICT": 409, "INTERNAL": 500, **INGEST_CODES}
Id = Annotated[str, Path(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.:-]+$")]
OptId = Annotated[str | None, Query(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.:-]+$")]
DocType = Literal["invoice", "credit_note", "quote", "statement", "contract", "other"]


class ScreenRequest(BaseModel):
    model_config = {"extra": "forbid"}
    name: str = Field(min_length=2, max_length=200)


def create_app(svc: Services | None = None) -> FastAPI:
    svc = svc or Services.from_settings(Settings())
    rt, s = Runtime(svc), svc.settings
    max_bytes = int(s.max_upload_mb * 2**20)
    app = FastAPI(title="Invoice Assurance API", version=VERSION, max_body_size=max_bytes + 2**20)
    bearer = HTTPBearer(auto_error=False)

    def principal(cred: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> Principal:
        p = resolve(s.app_dsn, cred.credentials) if cred else None
        if p is None:
            raise AppError("UNAUTHENTICATED", "Missing or invalid bearer token.")
        return p

    Who = Annotated[Principal, Depends(principal)]

    def run(p: Principal, scope: str, action: str, fn, tx: bool = True, **args) -> dict:
        return rt.call(p, scope, action, fn, args, tx=tx)

    @app.exception_handler(AppError)
    def app_error(request: Request, e: AppError):
        headers = {"WWW-Authenticate": "Bearer"} if e.code == "UNAUTHENTICATED" else None
        return JSONResponse(e.envelope(), status_code=STATUS.get(e.code, 500), headers=headers)

    @app.exception_handler(RequestValidationError)
    def validation_error(request: Request, e: RequestValidationError):
        msg = "; ".join(f"{'.'.join(str(x) for x in err['loc'])}: {err['msg']}" for err in e.errors())
        return JSONResponse(AppError("VALIDATION_ERROR", msg).envelope(), status_code=422)

    # ---------------- health ----------------
    @app.get("/health")
    def health() -> JSONResponse:
        """Liveness + readiness: database reachable as the app role, OFAC list loaded, parsers registered."""
        out = {"status": "ok", "version": VERSION, "parsers": sorted(p.mime for p in parsers()),
               "retriever": s.retriever, "database": "ok"}
        try:
            with connect(s.app_dsn, s) as conn:
                row = conn.execute("select entries, as_of from sanctions_list where list = 'OFAC SDN'").fetchone()
            out["sanctions_list"] = {"entries": row[0], "as_of": row[1]} if row else None
            if not row or not row[0]:
                out["status"] = "degraded"
        except psycopg.Error:
            out.update(status="unavailable", database="unreachable")
            return JSONResponse(out, status_code=503)
        return JSONResponse(out)

    # ---------------- documents ----------------
    @app.post("/v1/documents", status_code=201)
    async def upload(p: Who, file: UploadFile, response: Response) -> dict:
        """Ingest one file (multipart field `file`). Re-sending the same file returns the existing document (200)."""
        data = await file.read(max_bytes + 1)  # never more than the limit + 1 byte in memory
        from starlette.concurrency import run_in_threadpool
        out = await run_in_threadpool(run, p, "write", "document_ingest", ingest_svc.ingest, tx=False,
                                      filename=file.filename or "", data=data, source="api")
        if out["status"] == "already_ingested":
            response.status_code = 200
        return out

    @app.get("/v1/documents")
    def list_documents(p: Who, since: datetime | None = None, limit: Annotated[int, Query(ge=1, le=100)] = 20,
                       offset: Annotated[int, Query(ge=0)] = 0) -> dict:
        return run(p, "read", "intake_list_new", q.list_documents, since=since, limit=limit, offset=offset)

    @app.get("/v1/documents/{document_id}")
    def get_document(p: Who, document_id: Id) -> dict:
        return run(p, "read", "document_get", q.get_document, document_id=document_id)

    @app.get("/v1/documents/{document_id}/classification")
    def classification(p: Who, document_id: Id) -> dict:
        return run(p, "read", "intake_classify_document", q.classify_document, document_id=document_id)

    @app.get("/v1/documents/{document_id}/file")
    def document_file(p: Who, document_id: Id) -> Response:
        out = run(p, "read", "document_file", lambda ctx, document_id: dict(zip(("filename", "mime", "data"),
                                                                                q.document_file(ctx, document_id))),
                  document_id=document_id)
        safe = "".join(c if c.isalnum() or c in "._-" else "_" for c in out["filename"])
        return Response(out["data"], media_type=out["mime"], headers={"Content-Disposition": f'inline; filename="{safe}"'})

    @app.get("/v1/search")
    def search(p: Who, q_: Annotated[str, Query(alias="q", min_length=2, max_length=200)], doc_type: DocType | None = None,
               supplier_id: OptId = None, k: Annotated[int, Query(ge=1, le=20)] = 5) -> dict:
        """Keyword search over all ingested documents; every passage cites file name and page."""
        return run(p, "read", "documents_search", q.search, query=q_, doc_type=doc_type, supplier_id=supplier_id, k=k)

    # ---------------- invoices ----------------
    @app.get("/v1/invoices/{invoice_id}")
    def invoice(p: Who, invoice_id: Id) -> dict:
        return run(p, "read", "invoice_get", q.get_invoice, invoice_id=invoice_id)

    @app.get("/v1/invoices/{invoice_id}/fields")
    def invoice_fields(p: Who, invoice_id: Id) -> dict:
        return run(p, "read", "invoice_extract_fields", q.extract_fields, document_id=invoice_id)

    @app.get("/v1/invoices/{invoice_id}/evaluation")
    def evaluation(p: Who, invoice_id: Id) -> dict:
        return run(p, "read", "assurance_evaluate_invoice", q.evaluate_invoice, invoice_id=invoice_id)

    @app.get("/v1/invoices/{invoice_id}/duplicates")
    def duplicates(p: Who, invoice_id: Id) -> dict:
        return run(p, "read", "intake_detect_duplicate", q.detect_duplicate, document_id=invoice_id)

    # ---------------- contracts, ERP, vendors, reference ----------------
    @app.get("/v1/contracts/search")
    def contract_search(p: Who, q_: Annotated[str, Query(alias="q", min_length=2, max_length=200)], supplier_id: OptId = None,
                        k: Annotated[int, Query(ge=1, le=10)] = 5) -> dict:
        return run(p, "read", "contract_search_clauses", q.search_clauses, query=q_, supplier_id=supplier_id, k=k)

    @app.get("/v1/contracts/{supplier_id}")
    def contract(p: Who, supplier_id: Id, as_of: date | None = None) -> dict:
        return run(p, "read", "contract_get_terms", q.contract_terms, supplier_id=supplier_id, as_of=as_of)

    @app.get("/v1/purchase-orders/{po_number}")
    def purchase_order(p: Who, po_number: Annotated[int, Path(ge=1)]) -> dict:
        return run(p, "read", "erp_get_purchase_order", q.purchase_order, po_number=po_number)

    @app.get("/v1/suppliers/{supplier_id}")
    def supplier(p: Who, supplier_id: Id) -> dict:
        return run(p, "read", "vendor_get_profile", q.vendor_profile, supplier_id=supplier_id)

    @app.get("/v1/suppliers/{supplier_id}/history")
    def supplier_history(p: Who, supplier_id: Id, months: Annotated[int | None, Query(ge=1, le=24)] = None,
                         as_of: date | None = None) -> dict:
        return run(p, "read", "erp_supplier_history", q.supplier_history, supplier_id=supplier_id, months=months, as_of=as_of)

    @app.post("/v1/sanctions/screen")
    def screen(p: Who, body: ScreenRequest) -> dict:
        return run(p, "read", "vendor_screen_sanctions", q.screen_sanctions, name=body.name)

    @app.get("/v1/reference")
    def reference(p: Who) -> dict:
        """Reference data behind the checks, with availability and as_of dates."""
        return run(p, "read", "reference_status", q.reference_status)

    @app.get("/v1/policy")
    def policy(p: Who) -> dict:
        return run(p, "read", "ap_policy", q.ap_policy)

    return app


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args()
    s = Settings()
    setup_logging(s.log_level)
    uvicorn.run(create_app(Services.from_settings(s)), host=args.host, port=args.port, log_config=None)


if __name__ == "__main__":
    main()
