"""Ingest the demo's sample PDFs through the normal ingestion service (same validation, parsing, dedupe and audit
as an API upload). The list comes from each tenant's `samples` file written by the generator: file, display name
and arrival time, oldest first, so duplicate detection sees originals before resends.

  uv run python -m load_samples            # every tenant
  uv run python -m load_samples --tenant nwt
"""

import argparse
import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from logs import setup_logging
from services.auth import Principal, RateLimiter
from services.ingest import ingest
from services.runtime import AppError, Runtime, Services, tenant_configs
from settings import Settings


def _utc(ts: str) -> datetime:
    d = datetime.fromisoformat(ts)
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def load_samples(svc: Services, cfg: dict) -> dict:
    path = Path(cfg.get("samples") or "")
    if not path.is_file():
        return {"error": f"no samples file at {path} (run: uv run python -m generate_scenarios)"}
    rt = Runtime(svc)
    p = Principal(cfg["tenant_id"], "sample-loader", "agent", frozenset({"read", "write"}))
    stats, failures = Counter(), []
    for s in sorted(json.loads(path.read_text()), key=lambda s: (s["received_at"], s["file"])):
        data = Path(s["file"]).read_bytes()
        try:
            out = rt.call(p, "write", "document_ingest", ingest,
                          {"filename": s["filename"], "data": data, "source": "sample",
                           "received_at": _utc(s["received_at"])}, tx=False)
            stats[f"{out['status']}:{out['doc_type']}"] += 1
        except AppError as e:
            failures.append({"file": s["file"], "code": e.code, "message": str(e)})
    return {"by_status_and_type": dict(sorted(stats.items())), "failures": failures}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tenant")
    args = ap.parse_args()
    s = Settings()
    setup_logging("WARNING")
    svc = Services.from_settings(s, limiter=RateLimiter(10**9))  # bulk load, not an abuse case
    out = {cfg["tenant_id"]: load_samples(svc, cfg) for cfg in tenant_configs(s) if not args.tenant or cfg["tenant_id"] == args.tenant}
    print(json.dumps(out, indent=1))
    if any(v.get("failures") or v.get("error") for v in out.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
