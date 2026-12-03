"""Tenant-scoped data access. Every query runs inside a transaction where `app.tenant` is set, as the
least-privilege role, so Postgres row-level security enforces isolation even if a query forgets a filter."""

from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row

from core.engine import Screener, norm_name
from core.models import Invoice


@contextmanager
def tenant_tx(dsn: str, tenant_id: str):
    # shortcut: one connection per call (~ms); add psycopg_pool when load testing says so
    with psycopg.connect(dsn, row_factory=dict_row) as conn, conn.transaction():
        conn.execute("select set_config('app.tenant', %s, true)", (tenant_id,))
        yield conn


class DbFacts:
    """core.engine.Facts over the app DB + the tenant's ERP adapter, as seen at one invoice's arrival."""

    def __init__(self, conn, erp, screener: Screener, received_before=None, exclude_id: str | None = None):
        self.conn, self.erp, self._screener = conn, erp, screener
        self.received_before, self.exclude_id = received_before, exclude_id
        self._vendors = {norm_name(r["name"]): r["profile"] for r in
                         conn.execute("select name, profile from supplier where onboarded")}

    @property
    def screener(self) -> Screener:
        return self._screener

    def vendor_by_name(self, name):
        return self._vendors.get(norm_name(name))

    def contract(self, supplier_id):
        row = self.conn.execute("select terms from contract where supplier_id = %s", (supplier_id,)).fetchone()
        return row["terms"] if row else None

    def purchase_order(self, po_id):
        return self.erp.purchase_order(po_id)

    def prior_invoices(self, supplier_key):
        # shortcut: scans the tenant's earlier invoices in Python (hundreds); index on a normalised name column at scale
        rows = self.conn.execute(
            "select i.invoice_id, i.supplier_id, i.fields from invoice i join document d using (tenant_id) "
            "where d.document_id = i.invoice_id and (%s::timestamptz is null or d.received_at < %s) and i.invoice_id <> %s",
            (self.received_before, self.received_before, self.exclude_id or ""))
        out = []
        for r in rows:
            if r["supplier_id"] == supplier_key or norm_name(r["fields"].get("supplier_name") or "") == supplier_key:
                out.append(Invoice.model_validate(r["fields"]))
        return out


def load_screening_list(dsn: str, name: str = "OFAC SDN") -> list[str]:
    """Sanctions names from the app DB. No list loaded is an error: screening must never silently pass."""
    with psycopg.connect(dsn) as conn:
        names = [r[0] for r in conn.execute("select name from sanctions_entity where list = %s", (name,))]
    if not names:
        raise RuntimeError(f"sanctions list '{name}' is empty: run load_app_db")
    return names
