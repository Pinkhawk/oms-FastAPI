from math import ceil
from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, extract

from app.core.database import get_db
from app.core.security import get_current_user_payload
from app.core.rbac import require_min_role
from app.models import Attendance, AttendanceStatusEnum
from app.schemas import CheckInRequest, AttendanceUpdate, AttendanceResponse
from app.tasks.jobs import generate_attendance_report

router = APIRouter(prefix="/attendance", tags=["Attendance"])


def _calc_hours(rec: Attendance):
    if rec.check_in and rec.check_out:
        rec.work_hours = round((rec.check_out - rec.check_in).total_seconds() / 3600, 2)


def _to_resp(rec: Attendance) -> dict:
    return AttendanceResponse(
        id=rec.id, employee_id=rec.employee_id,
        employee_name=rec.employee.full_name if rec.employee else None,
        date=rec.date, check_in=rec.check_in, check_out=rec.check_out,
        status=rec.status, work_hours=rec.work_hours, notes=rec.notes,
    ).model_dump(mode="json")


# ── Check In ───────────────────────────────────────────────────────────────────

@router.post("/check-in", status_code=status.HTTP_201_CREATED, summary="Employee check-in")
async def check_in(
    body:    CheckInRequest = CheckInRequest(),
    db:      AsyncSession = Depends(get_db),
    payload: dict = Depends(get_current_user_payload),
):
    """Record today's check-in time for the authenticated employee."""
    emp_id = int(payload["sub"])
    today  = date.today()

    existing = (await db.execute(
        select(Attendance).where(Attendance.employee_id == emp_id, Attendance.date == today)
    )).scalar_one_or_none()

    now = datetime.now(timezone.utc)

    if existing:
        if existing.check_in:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                f"Already checked in today at {existing.check_in.strftime('%H:%M')}")
        existing.check_in = now
        existing.status   = AttendanceStatusEnum.PRESENT
        await db.flush()
        return {"message": "Checked in", "attendance": _to_resp(existing)}

    rec = Attendance(employee_id=emp_id, date=today, check_in=now,
                     status=AttendanceStatusEnum.PRESENT, notes=body.notes)
    db.add(rec)
    await db.flush()
    await db.refresh(rec)
    return {"message": "Checked in successfully", "attendance": _to_resp(rec)}


# ── Check Out ──────────────────────────────────────────────────────────────────

@router.post("/check-out", summary="Employee check-out")
async def check_out(
    db:      AsyncSession = Depends(get_db),
    payload: dict = Depends(get_current_user_payload),
):
    """Record today's check-out time and calculate work hours."""
    emp_id = int(payload["sub"])
    today  = date.today()

    rec = (await db.execute(
        select(Attendance).where(Attendance.employee_id == emp_id, Attendance.date == today)
    )).scalar_one_or_none()

    if not rec or not rec.check_in:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "You haven't checked in today")
    if rec.check_out:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
            f"Already checked out at {rec.check_out.strftime('%H:%M')}")

    rec.check_out = datetime.now(timezone.utc)
    _calc_hours(rec)
    if rec.work_hours < 4:
        rec.status = AttendanceStatusEnum.HALF_DAY

    await db.flush()
    return {"message": "Checked out successfully", "attendance": _to_resp(rec)}


# ── My Attendance ──────────────────────────────────────────────────────────────

@router.get("/my", summary="Get own attendance records")
async def my_attendance(
    month:   int | None = Query(None, ge=1, le=12),
    year:    int | None = Query(None),
    page:    int = Query(1, ge=1),
    db:      AsyncSession = Depends(get_db),
    payload: dict = Depends(get_current_user_payload),
):
    emp_id = int(payload["sub"])
    y = year or date.today().year

    q = select(Attendance).where(Attendance.employee_id == emp_id)
    if month: q = q.where(extract("month", Attendance.date) == month)
    q = q.where(extract("year", Attendance.date) == y)

    total = (await db.execute(select(func.count()).select_from(q.subquery()))).scalar_one()
    recs  = (await db.execute(q.order_by(Attendance.date.desc()).offset((page - 1) * 31).limit(31))).scalars().all()

    return {
        "records": [_to_resp(r) for r in recs],
        "total":   total,
        "page":    page,
        "pages":   ceil(total / 31) if total else 1,
    }


# ── All Attendance (HR+) ───────────────────────────────────────────────────────

@router.get("/", summary="All attendance records (HR+)")
async def all_attendance(
    employee_id: int | None = Query(None),
    date_filter: date | None = Query(None, alias="date"),
    month:       int | None = Query(None, ge=1, le=12),
    year:        int | None = Query(None),
    att_status:  AttendanceStatusEnum | None = Query(None, alias="status"),
    page:        int = Query(1, ge=1),
    per_page:    int = Query(50, ge=1, le=100),
    db:          AsyncSession = Depends(get_db),
    _:           dict = Depends(require_min_role("hr")),
):
    """Get all employees' attendance. Requires HR role or above."""
    q = select(Attendance)
    if employee_id:  q = q.where(Attendance.employee_id == employee_id)
    if att_status:   q = q.where(Attendance.status == att_status)
    if date_filter:  q = q.where(Attendance.date == date_filter)
    if month:        q = q.where(extract("month", Attendance.date) == month)
    if year:         q = q.where(extract("year",  Attendance.date) == year)

    total = (await db.execute(select(func.count()).select_from(q.subquery()))).scalar_one()
    recs  = (await db.execute(q.order_by(Attendance.date.desc()).offset((page - 1) * per_page).limit(per_page))).scalars().all()

    return {
        "records":  [_to_resp(r) for r in recs],
        "total":    total,
        "page":     page,
        "pages":    ceil(total / per_page) if total else 1,
    }


# ── Manual Override (HR+) ──────────────────────────────────────────────────────

@router.put("/{record_id}", summary="Manually update attendance (HR+)")
async def update_attendance(
    record_id: int,
    body:      AttendanceUpdate,
    db:        AsyncSession = Depends(get_db),
    _:         dict = Depends(require_min_role("hr")),
):
    rec = await db.get(Attendance, record_id)
    if not rec:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Attendance record not found")

    if body.check_in  is not None: rec.check_in  = body.check_in
    if body.check_out is not None: rec.check_out = body.check_out
    if body.status    is not None: rec.status    = body.status
    if body.notes     is not None: rec.notes     = body.notes
    _calc_hours(rec)

    await db.flush()
    return {"message": "Attendance updated", "record": _to_resp(rec)}


# ── Async Report ───────────────────────────────────────────────────────────────

@router.post("/report", status_code=status.HTTP_202_ACCEPTED, summary="Request async attendance report")
async def request_report(
    employee_id: int | None = None,
    month:       int = Query(default=date.today().month, ge=1, le=12),
    year:        int = Query(default=date.today().year),
    payload:     dict = Depends(get_current_user_payload),
):
    """Queue a Celery task to generate a monthly attendance report."""
    emp_id = employee_id or int(payload["sub"])
    task   = generate_attendance_report.delay(emp_id, month, year)
    return {"message": "Report queued", "task_id": task.id}
