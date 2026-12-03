"""ERP adapter over a frozen snapshot file (same interface as WwiErp). Used for tenants without a live ERP
and in tests, so nothing needs SQL Server running."""

import json
from collections import defaultdict
from pathlib import Path


class SnapshotErp:
    def __init__(self, path: Path):
        snap = json.loads(Path(path).read_text())
        self.pos = {p["po_id"]: p for p in snap["purchase_orders"]}
        self.invoices = defaultdict(list)
        for i in sorted(snap["invoices"], key=lambda i: i["invoice_date"], reverse=True):
            self.invoices[i["supplier_id"]].append(
                {"invoice_number": i["invoice_number"], "invoice_date": i["invoice_date"], "po_id": i["po_id"],
                 "total": i["total"], "outstanding": None})  # the snapshot does not record balances: unknown, not zero

    def purchase_order(self, po_id: int) -> dict | None:
        return self.pos.get(po_id)

    def supplier_invoices(self, erp_supplier_id: int) -> list[dict]:
        return self.invoices.get(erp_supplier_id, [])
