"""Load the app database from tenant configs + generated data, and issue API tokens (PLAN.md §4.4, M3).

  uv run python -m load_app_db                      # schema + all tenants in config/tenants/
  uv run python -m load_app_db token wwi agent-1 agent   # prints a new bearer token once

Reloading a tenant replaces its documents, contracts and suppliers; tokens and the audit trail are kept.
"""

import argparse
import email
import hashlib
import json
import secrets
from email.policy import default
from pathlib import Path

import psycopg
import pypdfium2 as pdfium
import yaml
from psycopg import sql
from psycopg.types.json import Jsonb

from core.engine import norm_name
from extraction.invoice import for_engine
from extraction.pipeline import process
from plan_dataset import load_sdn_entities
from settings import Settings

SCHEMA = Path(__file__).resolve().parents[1] / "scripts" / "app_schema.sql"
ROLE_SCOPES = {"agent": ["read", "write"], "analyst": ["read", "write"],
               "approver": ["read", "write", "decide"], "auditor": ["read", "audit"]}
SDN_LIST = "OFAC SDN"
CACHE = Path("data/cache/intake")
MIME = {"pdf": "application/pdf", "jpg": "image/jpeg", "csv": "text/csv"}


def tenant_configs(settings: Settings) -> list[dict]:
    return [yaml.safe_load(p.read_text()) for p in sorted(Path(settings.tenants_dir).glob("*.yaml"))]


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _eml(path: Path) -> tuple[str, str, str]:
    m = email.message_from_bytes(path.read_bytes(), policy=default)
    body = m.get_body(("plain",))
    return str(m["From"]), str(m["Subject"] or ""), body.get_content().strip() if body else ""


def read_document(root: Path, d: dict) -> tuple[bytes, str, str | None, str, str]:
    """(content, mime, sender, subject, body) for one received document; email-only documents are their body."""
    src, sender, subject, body = d["source"], None, "", ""
    if src["channel"] == "email":
        sender, subject, body = _eml(root / d["tenant_id"] / "inbox" / f"{src['email_id']}.eml")
    if d["file"]:
        return (root / d["file"]).read_bytes(), MIME[d["file"].rsplit(".", 1)[1]], sender, subject, body
    return body.encode(), "message/rfc822", sender, subject, body


def load_tenant(cur, cfg: dict, root: Path, docs: list[dict]):
    t, base = cfg["tenant_id"], root / cfg["data_dir"]
    cur.execute("insert into tenant values (%s, %s, %s) on conflict (tenant_id) do update set name = excluded.name, "
                "config = excluded.config", (t, cfg["name"], Jsonb(cfg)))
    for table in ("invoice", "document", "contract_page", "contract", "supplier"):
        cur.execute(sql.SQL("delete from {} where tenant_id = %s").format(sql.Identifier(table)), (t,))

    vendors = json.loads((base / "vendors.json").read_text())
    unknown = json.loads((base / "unknown_suppliers.json").read_text())
    for onboarded, group in ((True, vendors), (False, unknown)):
        for v in group.values():
            cur.execute("insert into supplier values (%s,%s,%s,%s,%s,%s)",
                        (t, v["supplier_id"], v["erp_supplier_id"], v["name"], onboarded, Jsonb(v)))

    for c in json.loads((base / "contracts.json").read_text()).values():
        cur.execute("insert into contract values (%s,%s,%s,%s)", (t, c["contract_id"], c["supplier_id"], Jsonb(c)))
        for n, page in enumerate(pdfium.PdfDocument(str(base / "contracts" / f"{c['contract_id']}.pdf")), 1):
            cur.execute("insert into contract_page (tenant_id, contract_id, page, text) values (%s,%s,%s,%s)",
                        (t, c["contract_id"], n, page.get_textpage().get_text_range()))

    names = {norm_name(v["name"]): v["supplier_id"] for v in vendors.values()}
    for d in (d for d in docs if d["tenant_id"] == t):
        data, mime, sender, subject, body = read_document(root, d)
        r = process(data, mime, subject, body, cache=CACHE)
        c = r["classification"]
        cur.execute("insert into document values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (t, d["doc_id"], hashlib.sha256(data).hexdigest(), d["file"], mime, d["source"]["channel"],
                     d["received_at"] + "+00:00", sender, subject, d["source"]["filename"], body or None,
                     c["doc_type"], r["version"], c["confidence"], c["signals"]))
        if r["extraction"]:
            fields = for_engine(r["extraction"])
            supplier = names.get(norm_name(fields.get("supplier_name") or ""))
            cur.execute("insert into invoice values (%s,%s,%s,%s,%s,%s)",
                        (t, d["doc_id"], supplier, Jsonb(fields), r["version"], Jsonb(r["extraction"])))


def load_sanctions(cur, path: Path, name: str = SDN_LIST) -> str:
    """Load the SDN entity names; skipped when the file's hash is unchanged since the last load."""
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    cur.execute("select sha256 from sanctions_list where list = %s", (name,))
    if (row := cur.fetchone()) and row[0] == digest:
        return "unchanged"
    names = sorted(set(load_sdn_entities(path)))
    cur.execute("delete from sanctions_list where list = %s", (name,))
    cur.execute("insert into sanctions_list (list, sha256, entries) values (%s, %s, %s)", (name, digest, len(names)))
    with cur.copy("copy sanctions_entity (list, name) from stdin") as cp:
        for n in names:
            cp.write_row((name, n))
    return f"loaded {len(names)}"


def load(settings: Settings, only: str | None = None) -> dict:
    root = Path(settings.data_root)
    docs = [json.loads(line) for line in open("data/eval/ground_truth.jsonl")]
    counts = {}
    with psycopg.connect(settings.postgres_dsn) as conn, conn.cursor() as cur:
        cur.execute(SCHEMA.read_text())
        cur.execute(sql.SQL("alter role assurance_app password {}").format(
            sql.Literal(settings.app_db_password.get_secret_value())))
        counts["sanctions"] = load_sanctions(cur, Path(settings.sdn_path))
        for cfg in tenant_configs(settings):
            if only and cfg["tenant_id"] != only:
                continue
            load_tenant(cur, cfg, root, docs)
            cur.execute("select (select count(*) from supplier where tenant_id=%(t)s), (select count(*) from contract where tenant_id=%(t)s),"
                        " (select count(*) from document where tenant_id=%(t)s), (select count(*) from invoice where tenant_id=%(t)s)",
                        {"t": cfg["tenant_id"]})
            counts[cfg["tenant_id"]] = dict(zip(("suppliers", "contracts", "documents", "invoices"), cur.fetchone()))
    return counts


def issue_token(settings: Settings, tenant: str, principal: str, role: str) -> str:
    token = "ia_" + secrets.token_urlsafe(32)
    with psycopg.connect(settings.postgres_dsn) as conn:
        conn.execute("insert into api_token values (%s,%s,%s,%s,%s)",
                     (token_hash(token), tenant, principal, role, ROLE_SCOPES[role]))
    return token


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd")
    t = sub.add_parser("token")
    t.add_argument("tenant")
    t.add_argument("principal")
    t.add_argument("role", choices=sorted(ROLE_SCOPES))
    args = ap.parse_args()
    s = Settings()
    if args.cmd == "token":
        print(issue_token(s, args.tenant, args.principal, args.role))
    else:
        print(json.dumps(load(s), indent=1))


if __name__ == "__main__":
    main()
