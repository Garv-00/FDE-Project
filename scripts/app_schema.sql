-- App database schema (PLAN.md §4.2, §5.5). Idempotent: safe to re-run.
-- Owner = the compose admin user. The MCP server connects as assurance_app, which is not the owner,
-- has no BYPASSRLS, and therefore only ever sees rows of the tenant set by `SET LOCAL app.tenant`.

create extension if not exists vector;

create table if not exists tenant (
  tenant_id   text primary key,
  name        text not null,
  config      jsonb not null default '{}'
);

-- Token hashes only (sha256 hex); the plaintext token is shown once at creation and never stored.
create table if not exists api_token (
  token_hash  text primary key check (token_hash ~ '^[0-9a-f]{64}$'),
  tenant_id   text not null references tenant,
  principal   text not null,
  role        text not null check (role in ('agent', 'analyst', 'approver', 'auditor')),
  scopes      text[] not null,
  revoked     boolean not null default false
);

create table if not exists supplier (
  tenant_id       text not null references tenant,
  supplier_id     text not null,
  erp_supplier_id int,
  name            text not null,
  onboarded       boolean not null,          -- false = seen on documents but not in the vendor master
  profile         jsonb not null,            -- bank, payment_days, po_required, tax_rate, flags, address
  primary key (tenant_id, supplier_id)
);

create table if not exists contract (
  tenant_id    text not null,
  contract_id  text not null,
  supplier_id  text not null,
  terms        jsonb not null,               -- shortcut: prices kept as jsonb, normalise to contract_price if querying by item
  primary key (tenant_id, contract_id),
  foreign key (tenant_id, supplier_id) references supplier
);
create index if not exists contract_supplier_idx on contract (tenant_id, supplier_id);

-- One row per PDF page: citations are (contract_id, page). Full-text search now; embeddings column for later.
create table if not exists contract_page (
  tenant_id    text not null,
  contract_id  text not null,
  page         int not null,
  text         text not null,
  tsv          tsvector generated always as (to_tsvector('english', text)) stored,
  embedding    vector(384),
  primary key (tenant_id, contract_id, page),
  foreign key (tenant_id, contract_id) references contract
);
create index if not exists contract_page_tsv_idx on contract_page using gin (tsv);

create table if not exists document (
  tenant_id     text not null references tenant,
  document_id   text not null,
  sha256        text,
  path          text,                        -- relative to the generated-data root; null for email-body documents
  mime          text,
  channel       text not null check (channel in ('email', 'folder')),
  received_at   timestamptz not null,
  sender        text,
  subject       text,
  filename      text,
  body          text,                        -- email body text, for documents that are only an email
  doc_type      text,
  doc_type_source text,
  primary key (tenant_id, document_id)
);
create index if not exists document_received_idx on document (tenant_id, received_at);

create table if not exists invoice (
  tenant_id     text not null,
  invoice_id    text not null,               -- = document_id
  supplier_id   text,
  fields        jsonb not null,              -- canonical Invoice (core/models.py)
  extractor     text not null,               -- which extractor produced `fields`
  primary key (tenant_id, invoice_id),
  foreign key (tenant_id, invoice_id) references document
);
create index if not exists invoice_supplier_idx on invoice (tenant_id, supplier_id);

-- M4: classifier confidence + signals, and per-field extraction provenance (value, page, bbox, confidence).
alter table document add column if not exists doc_type_confidence real;
alter table document add column if not exists doc_type_signals text[];
alter table invoice add column if not exists extraction jsonb;

-- Sanctions reference data: public lists shared by all tenants (no RLS), reloaded when the source file's hash changes.
create table if not exists sanctions_list (
  list       text primary key,
  sha256     text not null check (sha256 ~ '^[0-9a-f]{64}$'),
  entries    int not null,
  loaded_at  timestamptz not null default now()
);
create table if not exists sanctions_entity (
  list  text not null references sanctions_list on delete cascade,
  name  text not null,
  primary key (list, name)
);

-- Append-only, hash-chained per tenant: hash = sha256(prev_hash || canonical row).
create table if not exists audit_event (
  id          bigint generated always as identity primary key,
  tenant_id   text not null,
  ts          timestamptz not null default now(),
  principal   text not null,
  action      text not null,
  args_hash   text not null,
  result_code text not null,
  latency_ms  int not null,
  prev_hash   text not null,
  hash        text not null
);
create index if not exists audit_tenant_idx on audit_event (tenant_id, id);

create or replace function audit_chain() returns trigger language plpgsql as $$
begin
  perform pg_advisory_xact_lock(hashtext('audit:' || new.tenant_id));   -- serialise per tenant
  select coalesce((select hash from audit_event where tenant_id = new.tenant_id order by id desc limit 1),
                  repeat('0', 64)) into new.prev_hash;
  new.hash := encode(sha256(convert_to(new.prev_hash || '|' || new.tenant_id || '|' || new.ts::text || '|' ||
              new.principal || '|' || new.action || '|' || new.args_hash || '|' || new.result_code, 'UTF8')), 'hex');
  return new;
end $$;
create or replace function audit_immutable() returns trigger language plpgsql as $$
begin raise exception 'audit_event is append-only'; end $$;
drop trigger if exists audit_chain on audit_event;
create trigger audit_chain before insert on audit_event for each row execute function audit_chain();
drop trigger if exists audit_immutable on audit_event;
create trigger audit_immutable before update or delete on audit_event for each row execute function audit_immutable();

-- Row-level security: every tenant table, forced, keyed on the per-transaction setting.
-- current_setting(..., true) is NULL when unset, so a forgotten SET LOCAL returns no rows (fail closed).
do $$
declare t text;
begin
  foreach t in array array['tenant','supplier','contract','contract_page','document','invoice','audit_event'] loop
    execute format('alter table %I enable row level security', t);
    execute format('alter table %I force row level security', t);
    execute format('drop policy if exists tenant_isolation on %I', t);
    execute format($p$create policy tenant_isolation on %I using (tenant_id = (select current_setting('app.tenant', true)))
                      with check (tenant_id = (select current_setting('app.tenant', true)))$p$, t);
  end loop;
end $$;

-- Token lookup happens before the tenant is known, so the app role may not read api_token directly:
-- it gets one narrow security-definer function instead.
create or replace function resolve_token(p_hash text)
returns table (tenant_id text, principal text, role text, scopes text[])
language sql stable security definer set search_path = public as $$
  select tenant_id, principal, role, scopes from api_token where token_hash = p_hash and not revoked
$$;

-- Least-privilege app role (password set by the loader from APP_DB_PASSWORD).
do $$ begin
  if not exists (select from pg_roles where rolname = 'assurance_app') then
    create role assurance_app login nobypassrls;
  end if;
end $$;
revoke all on all tables in schema public from assurance_app;
grant usage on schema public to assurance_app;
grant select on sanctions_list, sanctions_entity to assurance_app;
grant select on tenant, supplier, contract, contract_page, document, invoice, audit_event to assurance_app;
grant insert on audit_event to assurance_app;                       -- no update/delete anywhere
revoke all on function resolve_token(text) from public;
grant execute on function resolve_token(text) to assurance_app;
