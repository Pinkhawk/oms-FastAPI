from math import ceil
from datetime import datetime, timezone, date

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_

from app.core.database import get_db
from app.core.security import get_current_user_payload
from app.core.rbac import require_min_role, ROLE_HIERARCHY
from app.models import Leave, LeaveStatusEnum
from app.schemas import LeaveApplyRequest, LeaveReviewRequest, LeaveResponse
from app.tasks.jobs import send_leave_notification

router = APIRouter(prefix="/leaves", tags=["Leaves"])


def _to_resp(leave: Leave) -> dict:
    return LeaveResponse(
        id=leave.id, employee_id=leave.employee_id,
        employee_name=leave.employee.full_name if leave.employee else None,
        leave_type=leave.leave_type, start_date=leave.start_date,
        end_date=leave.end_date, total_days=leave.total_days,
        reason=leave.reason, status=leave.status,
        reviewed_by=leave.reviewed_by,
        reviewer_name=leave.reviewer.full_name if leave.reviewer else None,
        review_comment=leave.review_comment,
        reviewed_at=leave.reviewed_at, applied_at=leave.applied_at,
    ).model_dump(mode="json")


# ── Apply ──────────────────────────────────────────────────────────────────────

@router.post("/apply", status_code=status.HTTP_201_CREATED, summary="Apply for leave")
async def apply_leave(
    body:    LeaveApplyRequest,
    db:      AsyncSession = Depends(get_db),
    payload: dict = Depends(get_current_user_payload),
):
    """Submit a new leave application. Validates for overlapping approved/pending leaves."""
    emp_id = int(payload["sub"])

    overlap = (await db.execute(
        select(Leave).where(
            and_(
                Leave.employee_id == emp_id,
                Leave.status.in_([LeaveStatusEnum.PENDING, LeaveStatusEnum.APPROVED]),
                Leave.start_date <= body.end_date,
                Leave.end_date   >= body.start_date,
            )
        )
    )).scalar_one_or_none()

    if overlap:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
            f"Overlapping leave already exists (ID: {overlap.id})")

    total_days = (body.end_date - body.start_date).days + 1

    leave = Leave(
        employee_id=emp_id, leave_type=body.leave_type,
        start_date=body.start_date, end_date=body.end_date,
        total_days=total_days, reason=body.reason,
    )
    db.add(leave)
    await db.flush()
    await db.refresh(leave)

    send_leave_notification.delay(leave.id, "applied")
    return {"message": "Leave applied successfully", "leave": _to_resp(leave)}


# ── My Leaves ──────────────────────────────────────────────────────────────────

@router.get("/my", summary="Get own leave history")
async def my_leaves(
    leave_status: LeaveStatusEnum | None = Query(None, alias="status"),
    year:         int | None = Query(None),
    page:         int = Query(1, ge=1),
    db:           AsyncSession = Depends(get_db),
    payload:      dict = Depends(get_current_user_payload),
):
    emp_id = int(payload["sub"])
    from sqlalchemy import extract

    q = select(Leave).where(Leave.employee_id == emp_id)
    if leave_status: q = q.where(Leave.status == leave_status)
    if year:         q = q.where(extract("year", Leave.start_date) == year)

    total = (await db.execute(select(func.count()).select_from(q.subquery()))).scalar_one()
    leaves = (await db.execute(q.order_by(Leave.applied_at.desc()).offset((page - 1) * 20).limit(20))).scalars().all()

    return {
        "leaves": [_to_resp(l) for l in leaves],
        "total":  total,
        "page":   page,
        "pages":  ceil(total / 20) if total else 1,
    }


# ── All Leaves (Manager+) ──────────────────────────────────────────────────────

@router.get("/", summary="All leave requests (Manager+)")
async def all_leaves(
    employee_id:  int | None = Query(None),
    leave_status: LeaveStatusEnum | None = Query(None, alias="status"),
    leave_type:   str | None = Query(None),
    page:         int = Query(1, ge=1),
    per_page:     int = Query(30, ge=1, le=100),
    db:           AsyncSession = Depends(get_db),
    _:            dict = Depends(require_min_role("manager")),
):
    """List all leave requests. Requires Manager role or above."""
    q = select(Leave)
    if employee_id:  q = q.where(Leave.employee_id == employee_id)
    if leave_status: q = q.where(Leave.status == leave_status)
    if leave_type:   q = q.where(Leave.leave_type == leave_type)

    total  = (await db.execute(select(func.count()).select_from(q.subquery()))).scalar_one()
    leaves = (await db.execute(q.order_by(Leave.applied_at.desc()).offset((page - 1) * per_page).limit(per_page))).scalars().all()

    return {
        "leaves":   [_to_resp(l) for l in leaves],
        "total":    total,
        "page":     page,
        "pages":    ceil(total / per_page) if total else 1,
    }


# ── Review (approve / reject) ──────────────────────────────────────────────────

@router.put("/{leave_id}/review", summary="Approve or reject a leave (Manager+)")
async def review_leave(
    leave_id: int,
    body:     LeaveReviewRequest,
    db:       AsyncSession = Depends(get_db),
    payload:  dict = Depends(require_min_role("manager")),
):
    """Approve or reject a pending leave request."""
    leave = await db.get(Leave, leave_id)
    if not leave:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Leave not found")
    if leave.status != LeaveStatusEnum.PENDING:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Leave is already {leave.status.value}")

    leave.status         = body.action
    leave.reviewed_by    = int(payload["sub"])
    leave.review_comment = body.comment
    leave.reviewed_at    = datetime.now(timezone.utc)

    await db.flush()
    send_leave_notification.delay(leave.id, body.action.value)
    return {"message": f"Leave {body.action.value}", "leave": _to_resp(leave)}


# ── Cancel ─────────────────────────────────────────────────────────────────────

@router.put("/{leave_id}/cancel", summary="Cancel a leave request")
async def cancel_leave(
    leave_id: int,
    db:       AsyncSession = Depends(get_db),
    payload:  dict = Depends(get_current_user_payload),
):
    """Cancel a pending or approved leave. Employees can cancel their own; HR+ can cancel any."""
    leave      = await db.get(Leave, leave_id)
    if not leave:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Leave not found")

    emp_id     = int(payload["sub"])
    user_role  = payload.get("role", "employee")
    is_own     = leave.employee_id == emp_id
    is_hr_plus = ROLE_HIERARCHY.get(user_role, 0) >= ROLE_HIERARCHY.get("hr", 0)

    if not (is_own or is_hr_plus):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Cannot cancel another employee's leave")

    if leave.status not in (LeaveStatusEnum.PENDING, LeaveStatusEnum.APPROVED):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Cannot cancel a {leave.status.value} leave")

    if leave.start_date <= date.today() and not is_hr_plus:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Cannot cancel a leave that has already started")

    leave.status = LeaveStatusEnum.CANCELLED
    await db.flush()
    send_leave_notification.delay(leave.id, "cancelled")
    return {"message": "Leave cancelled", "leave": _to_resp(leave)}
