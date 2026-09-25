"""Audit trail API routes."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.core.models import AuditEvent
from packages.core.schemas import AuditEventResponse, LifecycleTraceResponse
from packages.shared.database import get_db_session

router = APIRouter(prefix="/audit", tags=["Audit Log"])


@router.get("", response_model=list[AuditEventResponse])
async def list_audit_events(
    actor_id: str | None = Query(None, description="Filter by actor ID"),
    resource_id: str | None = Query(None, description="Filter by resource ID"),
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db_session),
) -> list[AuditEvent]:
    """Retrieve immutable audit event trail."""
    stmt = select(AuditEvent).order_by(AuditEvent.timestamp.desc()).limit(limit)

    if actor_id:
        stmt = stmt.where(AuditEvent.actor_id == actor_id)
    if resource_id:
        stmt = stmt.where(AuditEvent.resource_id == resource_id)

    result = await db.execute(stmt)
    return list(result.scalars().all())


@router.get("/resources/{resource_type}/{resource_id}", response_model=list[AuditEventResponse])
async def get_audit_trail_for_resource(
    resource_type: str,
    resource_id: str,
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db_session),
) -> list[AuditEvent]:
    """Retrieve all audit events for a specific resource type and ID."""
    stmt = (
        select(AuditEvent)
        .where(AuditEvent.resource_id == resource_id)
        .order_by(AuditEvent.timestamp.desc())
        .limit(limit)
    )
    result = await db.execute(stmt)
    return list(result.scalars().all())


@router.get("/traces/{trace_id}", response_model=LifecycleTraceResponse)
async def get_lifecycle_trace(
    trace_id: str,
    db: AsyncSession = Depends(get_db_session),
) -> LifecycleTraceResponse:
    """Retrieve complete end-to-end transaction trace across operation, transactions, audits, and webhooks."""
    from packages.core.models import FinancialOperation, Transaction, WebhookEvent

    # 1. Fetch operation by trace_id or operation_id
    op_stmt = (
        select(FinancialOperation)
        .where((FinancialOperation.trace_id == trace_id) | (FinancialOperation.operation_id == trace_id))
    )
    op = (await db.execute(op_stmt)).scalar_one_or_none()

    txs: list[Transaction] = []
    if op:
        tx_stmt = select(Transaction).where(Transaction.operation_id == op.id)
        txs = list((await db.execute(tx_stmt)).scalars().all())

    # 2. Fetch associated audit events
    audit_stmt = (
        select(AuditEvent)
        .where(
            (AuditEvent.trace_id == trace_id)
            | (AuditEvent.resource_id == trace_id)
            | (AuditEvent.resource_id == (op.operation_id if op else None))
            | (AuditEvent.resource_id == (op.mandate_id if op else None))
        )
        .order_by(AuditEvent.timestamp.asc())
    )
    audits = list((await db.execute(audit_stmt)).scalars().all())

    # 3. Fetch webhooks
    wh_stmt = select(WebhookEvent).where(WebhookEvent.trace_id == trace_id)
    webhooks = list((await db.execute(wh_stmt)).scalars().all())

    return LifecycleTraceResponse(
        trace_id=trace_id,
        operation=op,  # type: ignore[arg-type]
        transactions=txs,  # type: ignore[arg-type]
        audit_events=audits,  # type: ignore[arg-type]
        webhooks=webhooks,  # type: ignore[arg-type]
    )
