from math import ceil
from datetime import datetime, timezone, date

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_

from app.core.database import get_db
from app.core.security import get_current_user_payload
from app.core.rbac import require_min_role, require_roles, ROLE_HIERARCHY
from app.models import Payroll, PayrollStatusEnum
from app.schemas import PayrollCreate, PayrollUpdate, MarkPaidRequest, BulkPayrollRequest, PayrollResponse
from app.tasks.jobs import process_monthly_payroll

router = APIRouter(prefix="/payroll", tags=["Payroll"])


def _calc_net(p: Payroll):
    p.net_salary = p.basic_salary + p.hra + p.allowances - p.deductions - p.tax


def _to_resp(p: Payroll) -> dict:
    return PayrollResponse(
        id=p.id, employee_id=p.employee_id,
        employee_name=p.employee.full_name if p.employee else None,
        month=p.month, year=p.year, basic_salary=p.basic_salary,
        hra=p.hra, allowances=p.allowances, deductions=p.deductions,
        tax=p.tax, net_salary=p.net_salary, status=p.status,
        paid_at=p.paid_at, payment_ref=p.payment_ref, created_at=p.created_at,
    ).model_dump(mode="json")


# ── List ───────────────────────────────────────────────────────────────────────

@router.get("/", summary="List payroll records (HR+)")
async def list_payroll(
    employee_id:    int | None = Query(None),
    month:          int | None = Query(None, ge=1, le=12),
    year:           int | None = Query(None),
    payroll_status: PayrollStatusEnum | None = Query(None, alias="status"),
    page:           int = Query(1, ge=1),
    per_page:       int = Query(30, ge=1, le=100),
    db:             AsyncSession = Depends(get_db),
    _:              dict = Depends(require_min_role("hr")),
):
    """List all payroll records with optional filters. Requires HR or above."""
    q = select(Payroll)
    if employee_id:    q = q.where(Payroll.employee_id == employee_id)
    if month:          q = q.where(Payroll.month == month)
    if year:           q = q.where(Payroll.year == year)
    if payroll_status: q = q.where(Payroll.status == payroll_status)

    total   = (await db.execute(select(func.count()).select_from(q.subquery()))).scalar_one()
    records = (await db.execute(
        q.order_by(Payroll.year.desc(), Payroll.month.desc()).offset((page - 1) * per_page).limit(per_page)
    )).scalars().all()

    return {
        "payrolls": [_to_resp(p) for p in records],
        "total":    total,
        "page":     page,
        "pages":    ceil(total / per_page) if total else 1,
    }


# ── My Payslips ────────────────────────────────────────────────────────────────

@router.get("/my", summary="Get own payslips")
async def my_payslips(
    year:    int = Query(default=date.today().year),
    page:    int = Query(1, ge=1),
    db:      AsyncSession = Depends(get_db),
    payload: dict = Depends(get_current_user_payload),
):
    emp_id = int(payload["sub"])
    q = select(Payroll).where(Payroll.employee_id == emp_id, Payroll.year == year)

    total   = (await db.execute(select(func.count()).select_from(q.subquery()))).scalar_one()
    records = (await db.execute(q.order_by(Payroll.month.desc()).offset((page - 1) * 12).limit(12))).scalars().all()

    return {"payslips": [_to_resp(p) for p in records], "total": total}


# ── Get Single ─────────────────────────────────────────────────────────────────

@router.get("/{payroll_id}", summary="Get a single payroll record")
async def get_payroll(
    payroll_id: int,
    db:         AsyncSession = Depends(get_db),
    payload:    dict = Depends(get_current_user_payload),
):
    p = await db.get(Payroll, payroll_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Payroll record not found")

    emp_id     = int(payload["sub"])
    user_role  = payload.get("role", "employee")
    if p.employee_id != emp_id and ROLE_HIERARCHY.get(user_role, 0) < ROLE_HIERARCHY.get("hr", 0):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Access denied")

    return _to_resp(p)


# ── Create ─────────────────────────────────────────────────────────────────────

@router.post("/", status_code=status.HTTP_201_CREATED, summary="Create payroll record (HR+)")
async def create_payroll(
    body: PayrollCreate,
    db:   AsyncSession = Depends(get_db),
    _:    dict = Depends(require_min_role("hr")),
):
    exists = (await db.execute(
        select(Payroll).where(and_(
            Payroll.employee_id == body.employee_id,
            Payroll.month == body.month,
            Payroll.year  == body.year,
        ))
    )).scalar_one_or_none()

    if exists:
        raise HTTPException(status.HTTP_409_CONFLICT,
            f"Payroll already exists for this employee/month/year (ID: {exists.id})")

    p = Payroll(**body.model_dump())
    _calc_net(p)
    db.add(p)
    await db.flush()
    await db.refresh(p)
    return {"message": "Payroll created", "payroll": _to_resp(p)}


# ── Update ─────────────────────────────────────────────────────────────────────

@router.put("/{payroll_id}", summary="Update payroll record (HR+)")
async def update_payroll(
    payroll_id: int,
    body:       PayrollUpdate,
    db:         AsyncSession = Depends(get_db),
    _:          dict = Depends(require_min_role("hr")),
):
    p = await db.get(Payroll, payroll_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Payroll record not found")
    if p.status == PayrollStatusEnum.PAID:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Cannot update a paid payroll record")

    for field in ["basic_salary", "hra", "allowances", "deductions", "tax", "notes"]:
        val = getattr(body, field)
        if val is not None:
            setattr(p, field, val)

    _calc_net(p)
    await db.flush()
    return {"message": "Payroll updated", "payroll": _to_resp(p)}


# ── Mark Paid ──────────────────────────────────────────────────────────────────

@router.put("/{payroll_id}/mark-paid", summary="Mark payroll as paid (Admin+)")
async def mark_paid(
    payroll_id: int,
    body:       MarkPaidRequest = MarkPaidRequest(),
    db:         AsyncSession = Depends(get_db),
    _:          dict = Depends(require_roles("admin", "super_admin")),
):
    p = await db.get(Payroll, payroll_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Payroll record not found")
    if p.status == PayrollStatusEnum.PAID:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Payroll already marked as paid")

    p.status      = PayrollStatusEnum.PAID
    p.paid_at     = datetime.now(timezone.utc)
    p.payment_ref = body.payment_ref

    await db.flush()
    return {"message": "Payroll marked as paid", "payroll": _to_resp(p)}


# ── Bulk Process ───────────────────────────────────────────────────────────────

@router.post("/process-bulk", status_code=status.HTTP_202_ACCEPTED, summary="Bulk process payroll (Admin+)")
async def bulk_process(
    body: BulkPayrollRequest,
    _:    dict = Depends(require_roles("admin", "super_admin")),
):
    """Queue a Celery task to auto-generate payroll for all active employees."""
    task = process_monthly_payroll.delay(body.month, body.year)
    return {"message": "Payroll processing queued", "task_id": task.id, "month": body.month, "year": body.year}


# ── Delete ─────────────────────────────────────────────────────────────────────

@router.delete("/{payroll_id}", summary="Delete payroll record (Super Admin only)")
async def delete_payroll(
    payroll_id: int,
    db:         AsyncSession = Depends(get_db),
    _:          dict = Depends(require_roles("super_admin")),
):
    p = await db.get(Payroll, payroll_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Payroll record not found")
    if p.status == PayrollStatusEnum.PAID:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Cannot delete a paid payroll record")

    await db.delete(p)
    return {"message": "Payroll record deleted"}
