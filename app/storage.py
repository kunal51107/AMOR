from datetime import datetime, timezone

from sqlalchemy import JSON, ForeignKey, LargeBinary, String, create_engine, delete, event, select, update
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker
from sqlalchemy.pool import StaticPool

from .schemas import (
    Claim, Event, EventName, Evidence, Plan, ReflectionRound, Report, ResearchRequest, RunDetail,
    RunStatus, RunSummary, TERMINAL, Usage, utcnow,
)
from .config import ProviderName


class Base(DeclarativeBase):
    pass


class UserRow(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    password_hash: Mapped[str]
    created_at: Mapped[datetime]


class AuthSessionRow(Base):
    __tablename__ = "auth_sessions"
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    expires_at: Mapped[datetime] = mapped_column(index=True)


class CredentialRow(Base):
    __tablename__ = "provider_credentials"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    kind: Mapped[str] = mapped_column(String(8), primary_key=True)
    id: Mapped[str] = mapped_column(String(36), unique=True)
    provider: Mapped[str]
    model: Mapped[str | None]
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    nonce: Mapped[bytes] = mapped_column(LargeBinary(12))
    version: Mapped[int]
    status: Mapped[str]
    tested_at: Mapped[datetime]


class RunRow(Base):
    __tablename__ = "research_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    query: Mapped[str]
    provider: Mapped[str]
    request: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(12), index=True)
    created_at: Mapped[datetime] = mapped_column(index=True)
    updated_at: Mapped[datetime]
    plan: Mapped[dict | None] = mapped_column(JSON, default=None)
    usage: Mapped[dict | None] = mapped_column(JSON, default=None)
    warnings: Mapped[list] = mapped_column(JSON, default=list)
    stop_reason: Mapped[str | None]
    evidence: Mapped[list["EvidenceRow"]] = relationship(cascade="all, delete-orphan", passive_deletes=True)
    claims: Mapped[list["ClaimRow"]] = relationship(cascade="all, delete-orphan", passive_deletes=True)
    events: Mapped[list["EventRow"]] = relationship(cascade="all, delete-orphan", passive_deletes=True)
    reflections: Mapped[list["ReflectionRow"]] = relationship(cascade="all, delete-orphan", passive_deletes=True)
    report: Mapped["ReportRow | None"] = relationship(cascade="all, delete-orphan", passive_deletes=True)


class EvidenceRow(Base):
    __tablename__ = "research_evidence"

    run_id: Mapped[str] = mapped_column(ForeignKey("research_runs.id", ondelete="CASCADE"), primary_key=True)
    id: Mapped[str] = mapped_column(primary_key=True)
    position: Mapped[int]
    payload: Mapped[dict] = mapped_column(JSON)


class ClaimRow(Base):
    __tablename__ = "research_claims"

    run_id: Mapped[str] = mapped_column(ForeignKey("research_runs.id", ondelete="CASCADE"), primary_key=True)
    id: Mapped[str] = mapped_column(primary_key=True)
    position: Mapped[int]
    payload: Mapped[dict] = mapped_column(JSON)


class ReflectionRow(Base):
    __tablename__ = "research_reflections"

    run_id: Mapped[str] = mapped_column(ForeignKey("research_runs.id", ondelete="CASCADE"), primary_key=True)
    id: Mapped[int] = mapped_column(primary_key=True)
    payload: Mapped[dict] = mapped_column(JSON)


class ReportRow(Base):
    __tablename__ = "research_reports"

    run_id: Mapped[str] = mapped_column(ForeignKey("research_runs.id", ondelete="CASCADE"), primary_key=True)
    payload: Mapped[dict] = mapped_column(JSON)


class EventRow(Base):
    __tablename__ = "research_events"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("research_runs.id", ondelete="CASCADE"), index=True)
    name: Mapped[str]
    timestamp: Mapped[datetime]
    payload: Mapped[dict] = mapped_column(JSON)


def aware(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def summary(row: RunRow) -> RunSummary:
    return RunSummary(
        id=row.id, query=row.query, status=row.status, provider=row.provider,
        created_at=aware(row.created_at), updated_at=aware(row.updated_at),
    )


class Store:
    def __init__(self, url: str):
        if url.startswith(("postgres://", "postgresql://")):
            url = "postgresql+psycopg://" + url.split("://", 1)[1]
        kwargs = {}
        if url.startswith("sqlite"):
            kwargs["connect_args"] = {"check_same_thread": False}
            if url.endswith(":memory:") or url in {"sqlite://", "sqlite+pysqlite://"}:
                kwargs["poolclass"] = StaticPool
        elif url.startswith("postgresql+psycopg://"):
            kwargs["connect_args"] = {"options": "-c timezone=UTC", "connect_timeout": 10}
        self.engine = create_engine(url, hide_parameters=True, pool_pre_ping=True, **kwargs)
        if self.engine.dialect.name == "sqlite":
            @event.listens_for(self.engine, "connect")
            def configure_sqlite(connection, _):
                cursor = connection.cursor()
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.execute("PRAGMA busy_timeout=5000")
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.close()
        self.sessions = sessionmaker(self.engine)

    def start(self) -> None:
        from pathlib import Path
        from alembic import command
        from alembic.config import Config

        root = Path(__file__).resolve().parent.parent
        config = Config()
        config.set_main_option("script_location", str(root / "migrations"))
        with self.engine.connect() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")

    def create(self, run_id: str, request: ResearchRequest, provider: ProviderName, user_id: str | None = None) -> RunSummary:
        with self.sessions.begin() as session:
            now = utcnow()
            row = RunRow(
                id=run_id, user_id=user_id, query=request.query, provider=provider, request=request.model_dump(mode="json"),
                status="queued", created_at=now, updated_at=now,
            )
            session.add(row)
            session.flush()
            session.add(EventRow(run_id=run_id, name="run.queued", timestamp=now, payload={"provider": provider}))
            return summary(row)

    def event(
        self, run_id: str, name: EventName, data: dict, *, status: RunStatus | None = None,
        usage: Usage | None = None, plan: Plan | None = None, warnings: list[str] | None = None,
    ) -> None:
        with self.sessions.begin() as session:
            now = utcnow()
            fields = {"updated_at": now}
            if status is not None:
                fields["status"] = status
            if usage is not None:
                fields["usage"] = usage.model_dump(mode="json")
            if plan is not None:
                fields["plan"] = plan.model_dump(mode="json")
            if warnings is not None:
                fields["warnings"] = warnings
            session.execute(update(RunRow).where(RunRow.id == run_id).values(**fields))
            session.add(EventRow(run_id=run_id, name=name, timestamp=now, payload=data))

    def save_evidence(self, run_id: str, evidence: list[Evidence], *, replace: bool = True) -> None:
        with self.sessions.begin() as session:
            if replace:
                session.execute(delete(EvidenceRow).where(EvidenceRow.run_id == run_id))
            for index, item in enumerate(evidence):
                if not replace and session.get(EvidenceRow, (run_id, item.id)):
                    continue
                session.add(EvidenceRow(
                    run_id=run_id, id=item.id, position=index, payload=item.model_dump(mode="json"),
                ))

    def save_claims(self, run_id: str, claims: list[Claim]) -> None:
        with self.sessions.begin() as session:
            session.execute(delete(ClaimRow).where(ClaimRow.run_id == run_id))
            session.add_all(
                ClaimRow(run_id=run_id, id=item.id, position=index, payload=item.model_dump(mode="json"))
                for index, item in enumerate(claims)
            )

    def save_reflection(self, run_id: str, reflection: ReflectionRound) -> None:
        with self.sessions.begin() as session:
            session.add(ReflectionRow(run_id=run_id, id=reflection.round, payload=reflection.model_dump(mode="json")))

    def finish(self, report: Report, usage: Usage, warnings: list[str]) -> None:
        with self.sessions.begin() as session:
            now = utcnow()
            row = session.get(RunRow, report.run_id)
            if row is None:
                return
            row.status = report.status
            row.usage = usage.model_dump(mode="json")
            row.warnings = warnings
            row.stop_reason = report.stop_reason
            row.updated_at = now
            session.merge(ReportRow(run_id=report.run_id, payload=report.model_dump(mode="json")))
            data = {"status": report.status, "stop_reason": report.stop_reason, "usage": row.usage}
            session.add(EventRow(
                run_id=report.run_id, name="report.completed", timestamp=now,
                payload={"claims": len(report.claims), "unresolved": len(report.unresolved_claim_ids)},
            ))
            session.add(EventRow(
                run_id=report.run_id, name="run.failed" if report.status == "failed" else "run.completed",
                timestamp=now, payload=data,
            ))

    def unfinished(self) -> list[RunDetail]:
        with self.sessions() as session:
            ids = session.scalars(select(RunRow.id).where(RunRow.status.not_in(TERMINAL))).all()
        return [run for run_id in ids if (run := self.get(run_id)) is not None]

    def get(self, run_id: str) -> RunDetail | None:
        with self.sessions() as session:
            row = session.get(RunRow, run_id)
            if row is None:
                return None
            reflections = session.scalars(
                select(ReflectionRow).where(ReflectionRow.run_id == run_id).order_by(ReflectionRow.id)
            )
            return RunDetail(
                **summary(row).model_dump(), plan=row.plan, usage=row.usage, warnings=row.warnings,
                stop_reason=row.stop_reason, reflections=[item.payload for item in reflections],
            )

    def exists(self, run_id: str, user_id: str | None = None) -> bool:
        with self.sessions() as session:
            return session.scalar(select(RunRow.id).where(RunRow.id == run_id, RunRow.user_id == user_id)) is not None

    def history(self, offset: int, limit: int, user_id: str | None = None) -> list[RunSummary]:
        with self.sessions() as session:
            rows = session.scalars(
                select(RunRow).where(RunRow.user_id == user_id)
                .order_by(RunRow.created_at.desc(), RunRow.id.desc()).offset(offset).limit(limit)
            )
            return [summary(row) for row in rows]

    def evidence(self, run_id: str) -> list[Evidence]:
        with self.sessions() as session:
            rows = session.scalars(
                select(EvidenceRow.payload).where(EvidenceRow.run_id == run_id).order_by(EvidenceRow.position)
            )
            return [Evidence.model_validate(item) for item in rows]

    def claims(self, run_id: str) -> list[Claim]:
        with self.sessions() as session:
            rows = session.scalars(
                select(ClaimRow.payload).where(ClaimRow.run_id == run_id).order_by(ClaimRow.position)
            )
            return [Claim.model_validate(item) for item in rows]

    def report(self, run_id: str) -> Report | None:
        with self.sessions() as session:
            row = session.get(ReportRow, run_id)
            return Report.model_validate(row.payload) if row else None

    def events(self, run_id: str, after: int) -> tuple[list[Event], bool]:
        with self.sessions() as session:
            rows = session.scalars(
                select(EventRow).where(EventRow.run_id == run_id, EventRow.id > after)
                .order_by(EventRow.id).limit(100)
            )
            events = [Event(id=row.id, run_id=run_id, event=row.name, timestamp=aware(row.timestamp), data=row.payload)
                      for row in rows]
            terminal = session.scalar(select(RunRow.status).where(RunRow.id == run_id)) in TERMINAL
            return events, terminal
