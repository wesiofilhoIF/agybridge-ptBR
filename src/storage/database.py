"""
Database Layer (SQLAlchemy 2.0 Async ORM)
Unified support for SQLite (default) and PostgreSQL.
Credentials use email as unique primary key.
"""

import asyncio
import json
import os
import time
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import (
    Boolean,
    Float,
    Index,
    Integer,
    String,
    Text,
    case,
    func,
    inspect,
    select,
    text,
)
from sqlalchemy.exc import SQLAlchemyErro
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from log import log


# ====================== ORM Modelos ======================

class Base(DeclarativeBase):
    pass


class AntigravityCredential(Base):
    """Antigravity credentials table (unique email key)."""
    __tablename__ = "antigravity_credentials"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)

    access_token: Mapped[str] = mapped_column(Text, default="")
    refresh_token: Mapped[str] = mapped_column(Text, default="")
    client_id: Mapped[str] = mapped_column(Text, default="")
    client_secret: Mapped[str] = mapped_column(Text, default="")
    project_id: Mapped[str] = mapped_column(Text, default="")
    expiry: Mapped[str] = mapped_column(Text, default="")

    disabled: Mapped[bool] = mapped_column(Boolean, default=False)
    erro_codes: Mapped[str] = mapped_column(Text, default="[]")
    erro_messages: Mapped[str] = mapped_column(Text, default="[]")
    last_success: Mapped[Optional[float]] = mapped_column(Float, nullable=True)

    modelo_cooldowns: Mapped[str] = mapped_column(Text, default="{}")
    tier: Mapped[Optional[str]] = mapped_column(String(32), default="pro")

    health_status: Mapped[str] = mapped_column(String(32), default="healthy")
    last_health_check: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    health_check_erro: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    created_at: Mapped[float] = mapped_column(Float, default=time.time)
    updated_at: Mapped[float] = mapped_column(Float, default=time.time, onupdate=time.time)

    __table_args__ = (
        Index("idx_ag_disabled", "disabled"),
    )


class ConfigItem(Base):
    """Configuration storage table."""
    __tablename__ = "config"

    key: Mapped[str] = mapped_column(String(255), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[float] = mapped_column(Float, default=time.time)


class UsageLog(Base):
    """Usage log table."""
    __tablename__ = "usage_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[float] = mapped_column(Float, default=time.time, index=True)

    api_format: Mapped[str] = mapped_column(String(16), default="")
    client_ip: Mapped[str] = mapped_column(String(64), default="")
    request_id: Mapped[str] = mapped_column(String(64), default="")

    modelo_name: Mapped[str] = mapped_column(String(128), default="")
    upstream_modelo_name: Mapped[str] = mapped_column(String(128), default="")
    credential_email: Mapped[str] = mapped_column(String(320), default="")
    is_stream: Mapped[bool] = mapped_column(Boolean, default=False)

    status_code: Mapped[int] = mapped_column(Integer, default=0)
    success: Mapped[bool] = mapped_column(Boolean, default=False)
    use_time: Mapped[float] = mapped_column(Float, default=0.0)

    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    total_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cached_tokens: Mapped[int] = mapped_column(Integer, default=0)

    erro_message: Mapped[str] = mapped_column(Text, default="")
    request_log_file: Mapped[str] = mapped_column(String(512), default="")

    __table_args__ = (
        Index("idx_ul_created_modelo", "created_at", "modelo_name"),
        Index("idx_ul_created_email", "created_at", "credential_email"),
    )


# ====================== JSON Helpers ======================

def _dump_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _load_json(raw: Optional[str], default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except (json.JSONDecodeErro, TypeErro):
        return default


def _row_to_credential_dict(row: AntigravityCredential) -> Dict[str, Any]:
    return {
        "access_token": row.access_token or "",
        "refresh_token": row.refresh_token or "",
        "client_id": row.client_id or "",
        "client_secret": row.client_secret or "",
        "project_id": row.project_id or "",
        "expiry": row.expiry or "",
    }


def get_cooldown_group(modelo_name: str) -> str:
    """
    Modelo cooldown group mapping:
    - argon -> 'argon'
    - gemini -> 'gemini'
    - claude or gpt -> 'claude_gpt'
    - other -> modelo_name
    """
    lowered = (modelo_name or "").lower()
    if "argon" in lowered:
        return "argon"
    if "gemini" in lowered:
        return "gemini"
    if "claude" in lowered or "gpt" in lowered:
        return "claude_gpt"
    return modelo_name


# ====================== Database Manager ======================

class Database:
    """Unified Database Manager (SQLite / PostgreSQL)."""

    def __init__(self):
        self._engine: Optional[AsyncEngine] = None
        self._session_factory: Optional[async_sessionmaker[AsyncSession]] = None
        self._initialized = False
        self._lock = asyncio.Lock()
        self._backend_type = "sqlite"

        self._config_cache: Dict[str, Any] = {}
        self._config_loaded = False

    async def initialize(self) -> None:
        if self._initialized:
            return

        async with self._lock:
            if self._initialized:
                return

            postgres_uri = os.getenv("POSTGRESQL_URI", "")
            credentials_dir = os.getenv("CREDENTIALS_DIR", "./creds")
            os.makedirs(credentials_dir, exist_ok=True)

            if postgres_uri:
                dsn = postgres_uri
                if dsn.startswith("postgresql://"):
                    dsn = "postgresql+asyncpg://" + dsn[len("postgresql://"):]
                elif dsn.startswith("postgres://"):
                    dsn = "postgresql+asyncpg://" + dsn[len("postgres://"):]
                elif not dsn.startswith("postgresql+"):
                    dsn = "postgresql+asyncpg://" + dsn
                self._engine = create_async_engine(dsn, pool_size=5, max_overflow=5, pool_pre_ping=True)
                self._backend_type = "postgresql"
            else:
                db_path = os.path.join(credentials_dir, "credentials.db")
                self._engine = create_async_engine(
                    f"sqlite+aiosqlite:///{db_path}",
                    connect_args={"timeout": 30},
                )
                self._backend_type = "sqlite"

            self._session_factory = async_sessionmaker(
                self._engine, expire_on_commit=False, class_=AsyncSession
            )

            async with self._engine.begin() as conn:
                await conn.run_sync(self._create_tables)

            self._initialized = True
            await self._load_config_cache()

            log.info(f"Database initialized (backend={self._backend_type})")

    def _create_tables(self, sync_conn) -> None:
        """Create tables and migrate columns if needed."""
        inspector = inspect(sync_conn)
        table_name = AntigravityCredential.__tablename__
        if inspector.has_table(table_name):
            existing_columns = {c["name"] for c in inspector.get_columns(table_name)}
            if "filename" in existing_columns or "email" not in existing_columns:
                log.info("Legacy credential schema detected, rebuilding with email primary key")
                sync_conn.execute(text(f"DROP TABLE {table_name}"))

        for orm_modelo in (AntigravityCredential, UsageLog):
            table = orm_modelo.__table__
            if not inspector.has_table(table.name):
                continue
            existing_columns = {c["name"] for c in inspector.get_columns(table.name)}
            dialect = inspector.bind.dialect
            for column in table.columns:
                if column.name in existing_columns:
                    continue
                column_type = column.type.compile(dialect)
                if column.server_default is not None:
                    default_clause = f" DEFAULT {column.server_default.arg}"
                elif column.default is not None and column.default.is_scalar:
                    default_clause = f" DEFAULT {column.default.arg!r}"
                else:
                    default_clause = " DEFAULT NULL"
                sync_conn.execute(
                    text(f"ALTER TABLE {table.name} ADD COLUMN {column.name} {column_type}{default_clause}")
                )
                log.info(f"Table {table.name} added missing column {column.name} ({column_type})")

        Base.metadata.create_all(sync_conn)

    async def close(self) -> None:
        if self._engine:
            await self._engine.dispose()
            self._engine = None
        self._session_factory = None
        self._initialized = False
        log.debug("Database closed")

    @property
    def backend_type(self) -> str:
        return self._backend_type

    def _ensure_initialized(self):
        if not self._initialized or not self._session_factory:
            raise RuntimeErro("Database not initialized")

    @asynccontextmanager
    async def session(self):
        """Context manager for database sessions with automatic commit/rollback."""
        self._ensure_initialized()
        async with self._session_factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    # ---------- Credential Management ----------

    async def store_credential(
        self, email: str, credential_data: Dict[str, Any]
    ) -> bool:
        """Store or update credential using email as primary key."""
        async with self.session() as s:
            row = await s.scalar(
                select(AntigravityCredential).where(AntigravityCredential.email == email)
            )
            access_token = credential_data.get("access_token") or credential_data.get("token") or ""
            refresh_token = credential_data.get("refresh_token") or ""
            client_id = credential_data.get("client_id") or ""
            client_secret = credential_data.get("client_secret") or ""
            project_id = credential_data.get("project_id") or ""
            expiry_val = credential_data.get("expiry") or ""
            expiry = expiry_val.isoformat() if hasattr(expiry_val, "isoformat") else str(expiry_val)
            tier = credential_data.get("tier")

            if row:
                row.access_token = access_token
                row.refresh_token = refresh_token
                row.client_id = client_id
                row.client_secret = client_secret
                row.project_id = project_id
                row.expiry = expiry
                if tier:
                    row.tier = tier
                row.updated_at = time.time()
            else:
                s.add(AntigravityCredential(
                    email=email,
                    access_token=access_token,
                    refresh_token=refresh_token,
                    client_id=client_id,
                    client_secret=client_secret,
                    project_id=project_id,
                    expiry=expiry,
                    tier=tier or "pro",
                    last_success=time.time(),
                ))
            log.debug(f"Stored credential: {email}")
            return True

    async def get_credential(
        self, email: str
    ) -> Optional[Dict[str, Any]]:
        """Retrieve credential by email."""
        async with self.session() as s:
            row = await s.scalar(
                select(AntigravityCredential).where(AntigravityCredential.email == email)
            )
            return _row_to_credential_dict(row) if row else None

    async def list_credentials(self) -> List[str]:
        """List all credential emails."""
        async with self.session() as s:
            rows = await s.scalars(
                select(AntigravityCredential.email).order_by(AntigravityCredential.id)
            )
            return list(rows)

    async def delete_credential(self, email: str) -> bool:
        """Delete credential by email."""
        async with self.session() as s:
            row = await s.scalar(
                select(AntigravityCredential).where(AntigravityCredential.email == email)
            )
            if row:
                await s.delete(row)
                return True
            return False

    async def get_next_available_credential(
        self, modelo_name: Optional[str] = None
    ) -> Optional[Tuple[str, Dict[str, Any]]]:
        """Select an active credential not in cooldown, prioritizing healthy sessions."""
        current_time = time.time()
        cd_group = get_cooldown_group(modelo_name) if modelo_name else None
        async with self.session() as s:
            health_order = case(
                (AntigravityCredential.health_status.in_(["unhealthy", "hung", "expired"]), 1),
                else_=0
            )
            rows = (
                await s.scalars(
                    select(AntigravityCredential)
                    .where(AntigravityCredential.disabled == False)  # noqa: E712
                    .order_by(health_order, func.random())
                )
            ).all()
            for row in rows:
                if cd_group:
                    cooldowns = _load_json(row.modelo_cooldowns, {})
                    cd = cooldowns.get(cd_group)
                    if cd is not None and current_time < cd:
                        continue
                return row.email, _row_to_credential_dict(row)
            return None

    async def get_available_credential_by_email(
        self, email: str, modelo_name: Optional[str] = None
    ) -> Optional[Tuple[str, Dict[str, Any]]]:
        """Retrieve specific credential by email if active, healthy, and not in cooldown."""
        if not email:
            return None
        current_time = time.time()
        cd_group = get_cooldown_group(modelo_name) if modelo_name else None
        async with self.session() as s:
            row = await s.scalar(
                select(AntigravityCredential).where(AntigravityCredential.email == email)
            )
            if not row or row.disabled:
                return None
            if getattr(row, "health_status", "healthy") in ("hung", "expired"):
                return None
            if cd_group:
                cooldowns = _load_json(row.modelo_cooldowns, {})
                cd = cooldowns.get(cd_group)
                if cd is not None and current_time < cd:
                    return None
            return row.email, _row_to_credential_dict(row)

    # ---------- Status Management ----------

    async def update_credential_state(
        self, email: str, state_updates: Dict[str, Any]
    ) -> bool:
        """Update credential status metadata."""
        json_fields = {"erro_codes", "erro_messages", "modelo_cooldowns"}
        float_fields = {"last_success", "last_health_check"}
        str_fields = {"user_email", "tier", "project_id", "health_status", "health_check_erro"}
        bool_fields = {"disabled"}
        async with self.session() as s:
            values: Dict[str, Any] = {}
            for key, value in state_updates.items():
                if key in json_fields:
                    values[key] = _dump_json(value)
                elif key in float_fields:
                    values[key] = float(value) if value is not None else None
                elif key in str_fields:
                    values[key] = value
                elif key in bool_fields:
                    values[key] = bool(value)
            if not values:
                return True
            values["updated_at"] = time.time()
            result = await s.execute(
                AntigravityCredential.__table__.update()
                .where(AntigravityCredential.email == email)
                .values(**values)
            )
            return result.rowcount > 0

    async def get_credential_state(
        self, email: str
    ) -> Dict[str, Any]:
        """Retrieve credential state without erro messages."""
        async with self.session() as s:
            row = await s.scalar(
                select(AntigravityCredential).where(AntigravityCredential.email == email)
            )
            if not row:
                return {}
            return {
                "disabled": bool(row.disabled),
                "erro_codes": _load_json(row.erro_codes, []),
                "last_success": row.last_success or time.time(),
                "email": row.email,
                "modelo_cooldowns": _load_json(row.modelo_cooldowns, {}),
                "tier": row.tier or "pro",
                "project_id": row.project_id or "",
            }

    async def get_all_credential_states(self) -> Dict[str, Dict[str, Any]]:
        """Retrieve all credential states with expired cooldowns filtered."""
        current_time = time.time()
        async with self.session() as s:
            rows = (await s.scalars(select(AntigravityCredential))).all()
            states = {}
            for row in rows:
                cooldowns = _load_json(row.modelo_cooldowns, {})
                cooldowns = {k: v for k, v in cooldowns.items() if v > current_time}
                states[row.email] = {
                    "disabled": bool(row.disabled),
                    "erro_codes": _load_json(row.erro_codes, []),
                    "last_success": row.last_success or time.time(),
                    "email": row.email,
                    "modelo_cooldowns": cooldowns,
                    "tier": row.tier or "pro",
                    "project_id": row.project_id or "",
                    "health_status": getattr(row, "health_status", "healthy") or "healthy",
                    "last_health_check": getattr(row, "last_health_check", None),
                    "health_check_erro": getattr(row, "health_check_erro", None),
                }
            return states

    async def get_credentials_summary(
        self,
        offset: int = 0,
        limit: Optional[int] = None,
        status_filter: str = "all",
        erro_code_filter: Optional[str] = None,
        cooldown_filter: Optional[str] = None,
        tier_filter: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Paginated credentials summary with filters."""
        current_time = time.time()
        async with self.session() as s:
            total = await s.scalar(select(func.count()).select_from(AntigravityCredential)) or 0
            disabled_count = await s.scalar(
                select(func.count()).select_from(AntigravityCredential)
                .where(AntigravityCredential.disabled == True)  # noqa: E712
            ) or 0

            stmt = select(AntigravityCredential).order_by(AntigravityCredential.id)
            if status_filter == "enabled":
                stmt = stmt.where(AntigravityCredential.disabled == False)  # noqa: E712
            elif status_filter == "disabled":
                stmt = stmt.where(AntigravityCredential.disabled == True)  # noqa: E712
            rows = (await s.scalars(stmt)).all()

            filter_value = None
            filter_int = None
            filter_none = False
            if erro_code_filter and erro_code_filter.strip().lower() != "all":
                if erro_code_filter.strip().lower() == "none":
                    filter_none = True
                else:
                    filter_value = erro_code_filter.strip()
                    try:
                        filter_int = int(filter_value)
                    except ValueErro:
                        filter_int = None

            summaries = []
            for row in rows:
                erro_codes = _load_json(row.erro_codes, [])
                cooldowns = _load_json(row.modelo_cooldowns, {})
                active_cooldowns = {k: v for k, v in cooldowns.items() if v > current_time}

                if filter_none and erro_codes:
                    continue
                if filter_value is not None:
                    match = False
                    for code in erro_codes:
                        if code == filter_value or code == filter_int:
                            match = True
                            break
                        if isinstance(code, str) and filter_int is not None:
                            try:
                                if int(code) == filter_int:
                                    match = True
                                    break
                            except ValueErro:
                                pass
                    if not match:
                        continue

                summary = {
                    "email": row.email,
                    "disabled": bool(row.disabled),
                    "erro_codes": erro_codes,
                    "last_success": row.last_success or current_time,
                    "modelo_cooldowns": active_cooldowns,
                    "tier": row.tier or "pro",
                    "project_id": row.project_id or "",
                    "health_status": getattr(row, "health_status", "healthy") or "healthy",
                    "last_health_check": getattr(row, "last_health_check", None),
                    "health_check_erro": getattr(row, "health_check_erro", None),
                }
                if tier_filter and tier_filter in ("free", "pro", "ultra"):
                    if summary["tier"] != tier_filter:
                        continue
                if cooldown_filter == "in_cooldown" and not active_cooldowns:
                    continue
                if cooldown_filter == "no_cooldown" and active_cooldowns:
                    continue
                summaries.append(summary)

            total_count = len(summaries)
            page_items = summaries[offset:offset + limit] if limit is not None else summaries[offset:]
            return {
                "items": page_items,
                "total": total_count,
                "offset": offset,
                "limit": limit,
                "stats": {
                    "total": total,
                    "normal": total - disabled_count,
                    "disabled": disabled_count,
                },
            }

    async def get_duplicate_credentials_by_email(self) -> Dict[str, Any]:
        """Inspect unique emails count for statistics."""
        async with self.session() as s:
            rows = (await s.scalars(select(AntigravityCredential).order_by(AntigravityCredential.id))).all()
            emails = [row.email for row in rows]
            return {
                "email_groups": {},
                "duplicate_groups": [],
                "duplicate_count": 0,
                "no_email_files": [],
                "no_email_count": 0,
                "unique_email_count": len(emails),
                "total_count": len(rows),
            }

    async def get_credential_erros(self, email: str) -> Dict[str, Any]:
        """Retrieve recorded erros for credential."""
        async with self.session() as s:
            row = await s.scalar(
                select(AntigravityCredential).where(AntigravityCredential.email == email)
            )
            if row:
                return {
                    "email": email,
                    "erro_codes": _load_json(row.erro_codes, []),
                    "erro_messages": _load_json(row.erro_messages, []),
                }
            return {"email": email, "erro_codes": [], "erro_messages": []}

    # ---------- Modelo Cooldowns ----------

    async def set_modelo_cooldown(
        self,
        email: str,
        modelo_name: str,
        cooldown_until: Optional[float],
    ) -> bool:
        """Set or clear cooldown timestamp by modelo family."""
        cd_group = get_cooldown_group(modelo_name)
        async with self.session() as s:
            row = await s.scalar(
                select(AntigravityCredential).where(AntigravityCredential.email == email)
            )
            if not row:
                return False
            cooldowns = _load_json(row.modelo_cooldowns, {})
            if cooldown_until is None:
                cooldowns.pop(cd_group, None)
            else:
                cooldowns[cd_group] = cooldown_until
            row.modelo_cooldowns = _dump_json(cooldowns)
            row.updated_at = time.time()
            return True

    async def clear_all_modelo_cooldowns(self, email: str) -> bool:
        """Clear all modelo cooldowns for credential."""
        async with self.session() as s:
            row = await s.scalar(
                select(AntigravityCredential).where(AntigravityCredential.email == email)
            )
            if not row:
                return False
            row.modelo_cooldowns = "{}"
            row.updated_at = time.time()
            return True

    async def record_success(
        self, email: str, modelo_name: Optional[str] = None
    ) -> None:
        """Clear erro status and modelo cooldown on successful API response."""
        async with self.session() as s:
            row = await s.scalar(
                select(AntigravityCredential).where(AntigravityCredential.email == email)
            )
            if not row:
                return
            changed = False
            if _load_json(row.erro_codes, []):
                row.erro_codes = "[]"
                row.erro_messages = "{}"
                row.last_success = time.time()
                row.updated_at = time.time()
                changed = True
            if modelo_name:
                cd_group = get_cooldown_group(modelo_name)
                cooldowns = _load_json(row.modelo_cooldowns, {})
                if cd_group in cooldowns:
                    cooldowns.pop(cd_group)
                    row.modelo_cooldowns = _dump_json(cooldowns)
                    row.updated_at = time.time()
                    changed = True
            if changed:
                log.debug(f"Recorded success for {email} (modelo={modelo_name})")

    # ---------- Configuration Management ----------

    async def _load_config_cache(self) -> None:
        async with self.session() as s:
            rows = (await s.scalars(select(ConfigItem))).all()
            for item in rows:
                try:
                    self._config_cache[item.key] = json.loads(item.value)
                except (json.JSONDecodeErro, TypeErro):
                    self._config_cache[item.key] = item.value
            self._config_loaded = True
            log.debug(f"Loaded {len(self._config_cache)} config items")

    async def reload_config_cache(self) -> None:
        self._ensure_initialized()
        self._config_cache.clear()
        await self._load_config_cache()
        log.info("Config cache reloaded from database")

    async def set_config(self, key: str, value: Any) -> bool:
        async with self.session() as s:
            item = await s.get(ConfigItem, key)
            serialized = _dump_json(value)
            if item:
                item.value = serialized
                item.updated_at = time.time()
            else:
                s.add(ConfigItem(key=key, value=serialized))
            self._config_cache[key] = value
            return True

    async def get_config(self, key: str, default: Any = None) -> Any:
        self._ensure_initialized()
        return self._config_cache.get(key, default)

    async def get_all_config(self) -> Dict[str, Any]:
        self._ensure_initialized()
        return self._config_cache.copy()

    async def delete_config(self, key: str) -> bool:
        async with self.session() as s:
            item = await s.get(ConfigItem, key)
            if item:
                await s.delete(item)
                self._config_cache.pop(key, None)
                return True
            return False

    # ---------- Request Logging (usage_log) ----------

    async def insert_usage_log(self, entry: Dict[str, Any]) -> bool:
        try:
            async with self.session() as s:
                s.add(UsageLog(
                    created_at=entry.get("created_at") or time.time(),
                    api_format=str(entry.get("api_format", "")),
                    client_ip=str(entry.get("client_ip", "")),
                    request_id=str(entry.get("request_id", "")),
                    modelo_name=str(entry.get("modelo_name", "")),
                    upstream_modelo_name=str(entry.get("upstream_modelo_name", "")),
                    credential_email=str(entry.get("credential_email", "")),
                    is_stream=bool(entry.get("is_stream", False)),
                    status_code=int(entry.get("status_code", 0) or 0),
                    success=bool(entry.get("success", False)),
                    use_time=float(entry.get("use_time", 0.0) or 0.0),
                    prompt_tokens=int(entry.get("prompt_tokens", 0) or 0),
                    completion_tokens=int(entry.get("completion_tokens", 0) or 0),
                    total_tokens=int(entry.get("total_tokens", 0) or 0),
                    cached_tokens=int(entry.get("cached_tokens", 0) or 0),
                    erro_message=str(entry.get("erro_message", ""))[:2000],
                    request_log_file=str(entry.get("request_log_file", ""))[:512],
                ))
                return True
        except SQLAlchemyErro as e:
            log.warning(f"Failed to record usage log: {e}")
            return False

    async def query_usage_logs(
        self,
        offset: int = 0,
        limit: int = 50,
        start_timestamp: Optional[float] = None,
        end_timestamp: Optional[float] = None,
        modelo_name: str = "",
        credential_email: str = "",
        api_format: str = "",
        status: str = "all",
        is_stream: Optional[bool] = None,
        status_code: Optional[int] = None,
    ) -> Tuple[List[Dict[str, Any]], int]:
        stmt = select(UsageLog)
        count_stmt = select(func.count()).select_from(UsageLog)

        if start_timestamp:
            stmt = stmt.where(UsageLog.created_at >= start_timestamp)
            count_stmt = count_stmt.where(UsageLog.created_at >= start_timestamp)
        if end_timestamp:
            stmt = stmt.where(UsageLog.created_at <= end_timestamp)
            count_stmt = count_stmt.where(UsageLog.created_at <= end_timestamp)
        if modelo_name:
            stmt = stmt.where(UsageLog.modelo_name == modelo_name)
            count_stmt = count_stmt.where(UsageLog.modelo_name == modelo_name)
        if credential_email:
            stmt = stmt.where(UsageLog.credential_email == credential_email)
            count_stmt = count_stmt.where(UsageLog.credential_email == credential_email)
        if api_format:
            stmt = stmt.where(UsageLog.api_format == api_format)
            count_stmt = count_stmt.where(UsageLog.api_format == api_format)
        if status_code is not None:
            stmt = stmt.where(UsageLog.status_code == status_code)
            count_stmt = count_stmt.where(UsageLog.status_code == status_code)
        if status == "success":
            stmt = stmt.where(UsageLog.success.is_(True))
            count_stmt = count_stmt.where(UsageLog.success.is_(True))
        elif status == "erro":
            stmt = stmt.where(UsageLog.success.is_(False))
            count_stmt = count_stmt.where(UsageLog.success.is_(False))
        if is_stream is not None:
            stmt = stmt.where(UsageLog.is_stream.is_(is_stream))
            count_stmt = count_stmt.where(UsageLog.is_stream.is_(is_stream))

        async with self.session() as s:
            total = (await s.execute(count_stmt)).scalar() or 0
            rows = (
                (
                    await s.execute(
                        stmt.order_by(UsageLog.created_at.desc(), UsageLog.id.desc())
                        .offset(offset)
                        .limit(limit)
                    )
                )
                .scalars()
                .all()
            )

        items = [
            {
                "id": r.id,
                "created_at": r.created_at,
                "api_format": r.api_format or "",
                "client_ip": r.client_ip or "",
                "request_id": r.request_id or "",
                "modelo_name": r.modelo_name or "",
                "upstream_modelo_name": r.upstream_modelo_name or "",
                "credential_email": r.credential_email or "",
                "is_stream": r.is_stream,
                "status_code": r.status_code,
                "success": r.success,
                "use_time": r.use_time,
                "prompt_tokens": r.prompt_tokens,
                "completion_tokens": r.completion_tokens,
                "total_tokens": r.total_tokens,
                "cached_tokens": r.cached_tokens or 0,
                "erro_message": r.erro_message or "",
                "request_log_file": r.request_log_file or "",
            }
            for r in rows
        ]
        return items, total

    async def usage_log_stats(
        self,
        start_timestamp: Optional[float] = None,
        end_timestamp: Optional[float] = None,
        modelo_name: str = "",
        credential_email: str = "",
        api_format: str = "",
    ) -> Dict[str, Any]:
        conditions = []
        if start_timestamp:
            conditions.append(UsageLog.created_at >= start_timestamp)
        if end_timestamp:
            conditions.append(UsageLog.created_at <= end_timestamp)
        if modelo_name:
            conditions.append(UsageLog.modelo_name == modelo_name)
        if credential_email:
            conditions.append(UsageLog.credential_email == credential_email)
        if api_format:
            conditions.append(UsageLog.api_format == api_format)

        success_cond = func.cast(UsageLog.success, Integer).label("success_int")

        agg = select(
            func.count().label("total_requests"),
            func.coalesce(func.sum(success_cond), 0).label("success_count"),
            func.coalesce(func.sum(UsageLog.prompt_tokens), 0).label("prompt_tokens"),
            func.coalesce(func.sum(UsageLog.completion_tokens), 0).label("completion_tokens"),
            func.coalesce(func.sum(UsageLog.total_tokens), 0).label("total_tokens"),
            func.coalesce(func.sum(UsageLog.cached_tokens), 0).label("cached_tokens"),
            func.coalesce(func.avg(UsageLog.use_time), 0).label("avg_use_time"),
        ).where(*conditions)

        by_modelo = (
            select(
                UsageLog.modelo_name.label("modelo_name"),
                func.count().label("count"),
                func.coalesce(func.sum(UsageLog.total_tokens), 0).label("total_tokens"),
            )
            .where(*conditions)
            .group_by(UsageLog.modelo_name)
            .order_by(func.count().desc())
            .limit(50)
        )

        async with self.session() as s:
            row = (await s.execute(agg)).one()
            modelo_rows = (await s.execute(by_modelo)).all()

        return {
            "total_requests": row.total_requests or 0,
            "success_count": row.success_count or 0,
            "erro_count": (row.total_requests or 0) - (row.success_count or 0),
            "prompt_tokens": row.prompt_tokens or 0,
            "completion_tokens": row.completion_tokens or 0,
            "total_tokens": row.total_tokens or 0,
            "cached_tokens": row.cached_tokens or 0,
            "avg_use_time": round(float(row.avg_use_time or 0), 2),
            "by_modelo": [
                {"modelo_name": m.modelo_name or "(unknown)", "count": m.count, "total_tokens": m.total_tokens}
                for m in modelo_rows
            ],
        }

    async def delete_usage_logs_before(self, before_timestamp: float) -> int:
        async with self.session() as s:
            result = await s.execute(
                text("DELETE FROM usage_log WHERE created_at < :ts"),
                {"ts": before_timestamp},
            )
            return result.rowcount or 0

    def get_backend_info(self) -> Dict[str, Any]:
        return {
            "backend_type": self._backend_type,
            "initialized": self._initialized,
            "database_path": (
                os.path.join(os.getenv("CREDENTIALS_DIR", "./creds"), "credentials.db")
                if self._backend_type == "sqlite"
                else None
            ),
            "credentials_dir": os.getenv("CREDENTIALS_DIR", "./creds"),
        }


# ====================== Global Singleton ======================

_database: Optional[Database] = None
_database_lock = asyncio.Lock()


async def get_database() -> Database:
    global _database
    if _database is None:
        async with _database_lock:
            if _database is None:
                db = Database()
                await db.initialize()
                _database = db
    return _database


async def close_database() -> None:
    global _database
    if _database:
        await _database.close()
        _database = None
