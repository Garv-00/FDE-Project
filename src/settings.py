"""App settings from environment / .env. Passwords are required (fail closed) and never printed."""

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    log_level: str = "INFO"

    # App database.
    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5433
    postgres_db: str = "assurance"
    postgres_user: str = "assurance"
    postgres_password: SecretStr
    app_db_password: SecretStr  # least-privilege role the API and MCP server use (RLS applies to it)
    db_connect_timeout_s: int = 5
    db_statement_timeout_ms: int = 15_000
    db_connect_retries: int = 3  # connecting is safe to retry; queries are not retried

    # Optional live ERP (WWI on SQL Server). Not needed to run: tenants use the ERP snapshot by default.
    mssql_host: str = "127.0.0.1"
    mssql_port: int = 1433
    mssql_sa_password: SecretStr | None = None  # only for restoring WWI and creating the read-only login
    mssql_ro_user: str = "assurance_ro"
    mssql_ro_password: SecretStr | None = None

    # Reference data (not documents): see data/reference/manifest.yaml for sources and as_of dates.
    reference_manifest: str = "data/reference/manifest.yaml"
    sdn_path: str = "data/reference/ofac_sdn.csv"
    tenants_dir: str = "config/tenants"

    # Ingestion pipeline.
    parser_plugins: list[str] = ["parsers.pdf", "parsers.image", "parsers.audio", "parsers.tabular", "parsers.text"]
    retriever: str = "keyword"
    store_root: str = "data/store"      # original files, by tenant and sha256
    cache_dir: str = "data/cache/parse"  # parsed documents (OCR is slow), by sha256 + parser version
    ingest_dir: str = "data/inbox"      # the only folder the MCP ingest tool may read from
    max_upload_mb: float = 20
    max_pages: int = 50
    ocr_timeout_s: float = 120          # per document, all scanned pages together
    rate_limit_per_min: int = 60
    cookie_secure: bool = False         # set true behind HTTPS; localhost runs plain HTTP
    demo_password: SecretStr | None = None  # demo users' password (set by scripts/start.sh); no demo users when unset
    app_secret_key: SecretStr | None = None  # encrypts customer-tool secrets (Fernet key); tools with secrets need it
    connector_allowed_hosts: list[str] = ["127.0.0.1", "localhost", "crm-standin", "supplier-tool"]
    # Language model for the agents (agents/llm.py). none = deterministic, cited answers without a model.
    llm_provider: str = "none"              # none | anthropic | local (OpenAI-compatible, e.g. Ollama)
    llm_model: str = ""                     # e.g. Qwen2.5:latest (Ollama) or claude-opus-5-5
    llm_base_url: str = ""                  # local: http://127.0.0.1:11434/v1 (Ollama)
    anthropic_api_key: SecretStr | None = None  # LLM_PROVIDER=anthropic (or an `ant auth login` profile)
    # Knowledge layer: embeddings for vector search (hybrid with keyword). "none" = keyword search only.
    embedding_provider: str = "none"        # none | ollama | openai (any OpenAI-compatible /embeddings endpoint)
    embedding_model: str = ""               # e.g. nomic-embed-text (ollama), text-embedding-3-small (openai)
    embedding_base_url: str = ""            # ollama: http://127.0.0.1:11434 ; openai: https://api.openai.com/v1
    embedding_api_key: SecretStr | None = None
    # Agents: the public URL other agents use to reach this server's A2A endpoints (put in the Agent Cards).
    public_base_url: str = "http://127.0.0.1:8000"
    # Scheduled freshness jobs (python -m jobs). Off unless configured.
    sanctions_refresh_url: str = ""         # OFAC SDN CSV export URL; empty = never download
    masterdata_inbox: str = "data/inbox/masterdata"  # drop Excel master files here -> import preview for a person

    @property
    def postgres_dsn(self) -> str:
        pw = self.postgres_password.get_secret_value()
        return f"postgresql://{self.postgres_user}:{pw}@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"

    @property
    def app_dsn(self) -> str:
        pw = self.app_db_password.get_secret_value()
        return f"postgresql://assurance_app:{pw}@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
