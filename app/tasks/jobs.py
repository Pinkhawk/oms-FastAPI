import logging
from datetime import date, datetime, timezone

from sqlalchemy import create_engine, select, and_
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.tasks import celery_app

logger = logging.getLogger(__name__)

# Sync engine for Celery (Celery is sync)
sync_engine = create_engine(settings.SYNC_DATABASE_URL, pool_pre_ping=True)
SyncSession  = sessionmaker(bind=sync_engine, expire_on_commit=False)


@celery_app.task(bind=True, max_retries=3, default_retry_delay=60)
def process_monthly_payroll(self, month: int, year: int):
    """Bulk-generate payroll records for all active employees."""
    from app.models import Employee, Payroll, PayrollStatusEnum
    from decimal import Decimal

    try:
        with SyncSession() as session:
            employees = session.execute(
                select(Employee).where(Employee.is_active == True)
            ).scalars().all()

            created, skipped = 0, 0
            for emp in employees:
                exists = session.execute(
                    select(Payroll).where(
                        and_(Payroll.employee_id == emp.id, Payroll.month == month, Payroll.year == year)
                    )
                ).scalar_one_or_none()

                if exists:
                    skipped += 1
                    continue

                net = Decimal("30000") + Decimal("8000") + Decimal("5000") - Decimal("2000") - Decimal("3000")
                payroll = Payroll(
                    employee_id=emp.id, month=month, year=year,
                    basic_salary=Decimal("30000"), hra=Decimal("8000"),
                    allowances=Decimal("5000"), deductions=Decimal("2000"),
                    tax=Decimal("3000"), net_salary=net,
                )
                session.add(payroll)
                created += 1

            session.commit()
            logger.info(f"Payroll processed: created={created}, skipped={skipped}")
            return {"created": created, "skipped": skipped, "month": month, "year": year}

    except Exception as exc:
        logger.error(f"Payroll task error: {exc}")
        raise self.retry(exc=exc)


@celery_app.task(bind=True, max_retries=3, default_retry_delay=30)
def send_leave_notification(self, leave_id: int, action: str):
    """Send notification when leave status changes."""
    from app.models import Leave

    try:
        with SyncSession() as session:
            leave = session.get(Leave, leave_id)
            if not leave:
                return {"error": "Leave not found"}

            employee = leave.employee
            messages = {
                "applied":   f"Leave application submitted ({leave.total_days} days from {leave.start_date}).",
                "approved":  f"Your leave {leave.start_date}–{leave.end_date} has been APPROVED.",
                "rejected":  f"Your leave {leave.start_date}–{leave.end_date} has been REJECTED.",
                "cancelled": "Your leave application has been CANCELLED.",
            }
            logger.info(f"[Notification] To={employee.email} | {messages.get(action, action)}")
            # TODO: integrate with SES/SMTP/Firebase here
            return {"sent_to": employee.email, "action": action}
    except Exception as exc:
        raise self.retry(exc=exc)


@celery_app.task
def auto_mark_absent():
    """Daily: mark employees absent if no attendance and not on approved leave."""
    from app.models import Employee, Attendance, Leave, AttendanceStatusEnum, LeaveStatusEnum

    today = date.today()
    with SyncSession() as session:
        on_leave_ids = {
            row.employee_id for row in session.execute(
                select(Leave.employee_id).where(
                    and_(
                        Leave.start_date <= today,
                        Leave.end_date >= today,
                        Leave.status == LeaveStatusEnum.APPROVED,
                    )
                )
            ).all()
        }

        employees = session.execute(select(Employee).where(Employee.is_active == True)).scalars().all()
        marked = 0

        for emp in employees:
            has_rec = session.execute(
                select(Attendance).where(
                    and_(Attendance.employee_id == emp.id, Attendance.date == today)
                )
            ).scalar_one_or_none()

            if not has_rec and emp.id not in on_leave_ids:
                session.add(Attendance(employee_id=emp.id, date=today, status=AttendanceStatusEnum.ABSENT))
                marked += 1

        session.commit()
        logger.info(f"auto_mark_absent: {marked} employees marked absent for {today}")
        return {"date": str(today), "marked_absent": marked}


@celery_app.task
def generate_attendance_report(employee_id: int, month: int, year: int):
    """Generate monthly attendance summary for an employee."""
    from app.models import Attendance, AttendanceStatusEnum
    from sqlalchemy import extract

    with SyncSession() as session:
        records = session.execute(
            select(Attendance).where(
                and_(
                    Attendance.employee_id == employee_id,
                    extract("month", Attendance.date) == month,
                    extract("year",  Attendance.date) == year,
                )
            )
        ).scalars().all()

        return {
            "employee_id":      employee_id,
            "month":            month,
            "year":             year,
            "total_days":       len(records),
            "present":          sum(1 for r in records if r.status == AttendanceStatusEnum.PRESENT),
            "absent":           sum(1 for r in records if r.status == AttendanceStatusEnum.ABSENT),
            "half_day":         sum(1 for r in records if r.status == AttendanceStatusEnum.HALF_DAY),
            "on_leave":         sum(1 for r in records if r.status == AttendanceStatusEnum.ON_LEAVE),
            "total_work_hours": round(sum(r.work_hours or 0 for r in records), 2),
        }
