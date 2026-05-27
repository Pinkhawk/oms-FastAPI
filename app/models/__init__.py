from datetime import datetime, date
from decimal import Decimal
from enum import Enum as PyEnum

from sqlalchemy import (
    Integer, String, Boolean, Text, Date, DateTime,
    Numeric, Float, ForeignKey, UniqueConstraint, Enum
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.core.database import Base


# ── Enums ──────────────────────────────────────────────────────────────────────

class RoleEnum(str, PyEnum):
    EMPLOYEE    = "employee"
    MANAGER     = "manager"
    HR          = "hr"
    ADMIN       = "admin"
    SUPER_ADMIN = "super_admin"


class LeaveStatusEnum(str, PyEnum):
    PENDING   = "pending"
    APPROVED  = "approved"
    REJECTED  = "rejected"
    CANCELLED = "cancelled"


class LeaveTypeEnum(str, PyEnum):
    CASUAL    = "casual"
    SICK      = "sick"
    ANNUAL    = "annual"
    UNPAID    = "unpaid"
    MATERNITY = "maternity"
    PATERNITY = "paternity"


class AttendanceStatusEnum(str, PyEnum):
    PRESENT  = "present"
    ABSENT   = "absent"
    HALF_DAY = "half_day"
    ON_LEAVE = "on_leave"


class PayrollStatusEnum(str, PyEnum):
    PENDING   = "pending"
    PROCESSED = "processed"
    PAID      = "paid"


# ── Models ─────────────────────────────────────────────────────────────────────

class Department(Base):
    __tablename__ = "departments"

    id:          Mapped[int]           = mapped_column(Integer, primary_key=True, index=True)
    name:        Mapped[str]           = mapped_column(String(100), unique=True, nullable=False)
    description: Mapped[str | None]    = mapped_column(Text)
    manager_id:  Mapped[int | None]    = mapped_column(ForeignKey("employees.id"), nullable=True)
    created_at:  Mapped[datetime]      = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at:  Mapped[datetime]      = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    employees: Mapped[list["Employee"]] = relationship(
        "Employee", foreign_keys="Employee.department_id", back_populates="department", lazy="select"
    )
    manager: Mapped["Employee | None"] = relationship(
        "Employee", foreign_keys=[manager_id], post_update=True, lazy="select"
    )


class Employee(Base):
    __tablename__ = "employees"

    id:              Mapped[int]            = mapped_column(Integer, primary_key=True, index=True)
    employee_code:   Mapped[str]            = mapped_column(String(20), unique=True, nullable=False, index=True)
    first_name:      Mapped[str]            = mapped_column(String(50), nullable=False)
    last_name:       Mapped[str]            = mapped_column(String(50), nullable=False)
    email:           Mapped[str]            = mapped_column(String(120), unique=True, nullable=False, index=True)
    password_hash:   Mapped[str | None]     = mapped_column(String(255))
    phone:           Mapped[str | None]     = mapped_column(String(20))
    role:            Mapped[RoleEnum]       = mapped_column(Enum(RoleEnum), default=RoleEnum.EMPLOYEE, nullable=False)
    department_id:   Mapped[int | None]     = mapped_column(ForeignKey("departments.id"), nullable=True)
    designation:     Mapped[str | None]     = mapped_column(String(100))
    date_of_joining: Mapped[date | None]    = mapped_column(Date)
    date_of_birth:   Mapped[date | None]    = mapped_column(Date)
    address:         Mapped[str | None]     = mapped_column(Text)
    is_active:       Mapped[bool]           = mapped_column(Boolean, default=True)
    oauth_provider:  Mapped[str | None]     = mapped_column(String(20))
    oauth_id:        Mapped[str | None]     = mapped_column(String(100))
    avatar_url:      Mapped[str | None]     = mapped_column(String(255))
    created_at:      Mapped[datetime]       = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at:      Mapped[datetime]       = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    department: Mapped["Department | None"] = relationship(
        "Department", foreign_keys=[department_id], back_populates="employees"
    )
    attendance: Mapped[list["Attendance"]] = relationship("Attendance", back_populates="employee")
    leaves:     Mapped[list["Leave"]]      = relationship("Leave", foreign_keys="Leave.employee_id", back_populates="employee")
    payrolls:   Mapped[list["Payroll"]]    = relationship("Payroll", back_populates="employee")

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"


class Attendance(Base):
    __tablename__ = "attendance"
    __table_args__ = (
        UniqueConstraint("employee_id", "date", name="uq_attendance_emp_date"),
    )

    id:          Mapped[int]                    = mapped_column(Integer, primary_key=True, index=True)
    employee_id: Mapped[int]                    = mapped_column(ForeignKey("employees.id"), nullable=False, index=True)
    date:        Mapped[date]                   = mapped_column(Date, nullable=False)
    check_in:    Mapped[datetime | None]        = mapped_column(DateTime(timezone=True))
    check_out:   Mapped[datetime | None]        = mapped_column(DateTime(timezone=True))
    status:      Mapped[AttendanceStatusEnum]   = mapped_column(Enum(AttendanceStatusEnum), default=AttendanceStatusEnum.PRESENT)
    work_hours:  Mapped[float]                  = mapped_column(Float, default=0.0)
    notes:       Mapped[str | None]             = mapped_column(Text)
    created_at:  Mapped[datetime]               = mapped_column(DateTime(timezone=True), server_default=func.now())

    employee: Mapped["Employee"] = relationship("Employee", back_populates="attendance")


class Leave(Base):
    __tablename__ = "leaves"

    id:             Mapped[int]              = mapped_column(Integer, primary_key=True, index=True)
    employee_id:    Mapped[int]              = mapped_column(ForeignKey("employees.id"), nullable=False, index=True)
    leave_type:     Mapped[LeaveTypeEnum]    = mapped_column(Enum(LeaveTypeEnum), nullable=False)
    start_date:     Mapped[date]             = mapped_column(Date, nullable=False)
    end_date:       Mapped[date]             = mapped_column(Date, nullable=False)
    total_days:     Mapped[int | None]       = mapped_column(Integer)
    reason:         Mapped[str]              = mapped_column(Text, nullable=False)
    status:         Mapped[LeaveStatusEnum]  = mapped_column(Enum(LeaveStatusEnum), default=LeaveStatusEnum.PENDING)
    reviewed_by:    Mapped[int | None]       = mapped_column(ForeignKey("employees.id"), nullable=True)
    review_comment: Mapped[str | None]       = mapped_column(Text)
    reviewed_at:    Mapped[datetime | None]  = mapped_column(DateTime(timezone=True))
    applied_at:     Mapped[datetime]         = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at:     Mapped[datetime]         = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    employee: Mapped["Employee"] = relationship("Employee", foreign_keys=[employee_id], back_populates="leaves")
    reviewer: Mapped["Employee | None"] = relationship("Employee", foreign_keys=[reviewed_by])


class Payroll(Base):
    __tablename__ = "payroll"
    __table_args__ = (
        UniqueConstraint("employee_id", "month", "year", name="uq_payroll_emp_month_year"),
    )

    id:           Mapped[int]               = mapped_column(Integer, primary_key=True, index=True)
    employee_id:  Mapped[int]               = mapped_column(ForeignKey("employees.id"), nullable=False, index=True)
    month:        Mapped[int]               = mapped_column(Integer, nullable=False)
    year:         Mapped[int]               = mapped_column(Integer, nullable=False)
    basic_salary: Mapped[Decimal]           = mapped_column(Numeric(12, 2), nullable=False)
    hra:          Mapped[Decimal]           = mapped_column(Numeric(12, 2), default=Decimal("0"))
    allowances:   Mapped[Decimal]           = mapped_column(Numeric(12, 2), default=Decimal("0"))
    deductions:   Mapped[Decimal]           = mapped_column(Numeric(12, 2), default=Decimal("0"))
    tax:          Mapped[Decimal]           = mapped_column(Numeric(12, 2), default=Decimal("0"))
    net_salary:   Mapped[Decimal | None]    = mapped_column(Numeric(12, 2))
    status:       Mapped[PayrollStatusEnum] = mapped_column(Enum(PayrollStatusEnum), default=PayrollStatusEnum.PENDING)
    paid_at:      Mapped[datetime | None]   = mapped_column(DateTime(timezone=True))
    payment_ref:  Mapped[str | None]        = mapped_column(String(100))
    notes:        Mapped[str | None]        = mapped_column(Text)
    created_at:   Mapped[datetime]          = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at:   Mapped[datetime]          = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    employee: Mapped["Employee"] = relationship("Employee", back_populates="payrolls")
