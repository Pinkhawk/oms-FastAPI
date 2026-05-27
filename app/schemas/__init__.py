from datetime import datetime, date
from decimal import Decimal
from typing import Optional
from pydantic import BaseModel, EmailStr, field_validator, model_validator
from app.models import RoleEnum, LeaveTypeEnum, LeaveStatusEnum, AttendanceStatusEnum, PayrollStatusEnum


# ── Base ───────────────────────────────────────────────────────────────────────

class OrmBase(BaseModel):
    model_config = {"from_attributes": True}


# ── Auth ───────────────────────────────────────────────────────────────────────

class RegisterRequest(BaseModel):
    first_name:    str
    last_name:     str
    email:         EmailStr
    password:      str
    employee_code: str
    phone:         Optional[str] = None
    role:          RoleEnum = RoleEnum.EMPLOYEE

    @field_validator("password")
    @classmethod
    def password_min_length(cls, v):
        if len(v) < 8:
            raise ValueError("Password must be at least 8 characters")
        return v


class LoginRequest(BaseModel):
    email:    EmailStr
    password: str


class TokenResponse(BaseModel):
    access_token:  str
    refresh_token: str
    token_type:    str = "bearer"


class RefreshRequest(BaseModel):
    refresh_token: str


# ── Department ─────────────────────────────────────────────────────────────────

class DepartmentCreate(BaseModel):
    name:        str
    description: Optional[str] = None
    manager_id:  Optional[int] = None


class DepartmentUpdate(BaseModel):
    name:        Optional[str] = None
    description: Optional[str] = None
    manager_id:  Optional[int] = None


class DepartmentResponse(OrmBase):
    id:             int
    name:           str
    description:    Optional[str]
    manager_id:     Optional[int]
    employee_count: Optional[int] = 0
    created_at:     datetime


# ── Employee ───────────────────────────────────────────────────────────────────

class EmployeeCreate(BaseModel):
    first_name:      str
    last_name:       str
    email:           EmailStr
    employee_code:   str
    password:        Optional[str] = None
    phone:           Optional[str] = None
    role:            RoleEnum = RoleEnum.EMPLOYEE
    department_id:   Optional[int] = None
    designation:     Optional[str] = None
    date_of_joining: Optional[date] = None
    date_of_birth:   Optional[date] = None
    address:         Optional[str] = None


class EmployeeUpdate(BaseModel):
    first_name:      Optional[str] = None
    last_name:       Optional[str] = None
    phone:           Optional[str] = None
    designation:     Optional[str] = None
    address:         Optional[str] = None
    date_of_birth:   Optional[date] = None
    department_id:   Optional[int] = None
    role:            Optional[RoleEnum] = None
    is_active:       Optional[bool] = None
    password:        Optional[str] = None


class EmployeeResponse(OrmBase):
    id:              int
    employee_code:   str
    first_name:      str
    last_name:       str
    full_name:       str
    email:           str
    phone:           Optional[str]
    role:            RoleEnum
    department_id:   Optional[int]
    department:      Optional[str] = None
    designation:     Optional[str]
    date_of_joining: Optional[date]
    is_active:       bool
    avatar_url:      Optional[str]
    created_at:      datetime

    @classmethod
    def from_orm_with_dept(cls, emp) -> "EmployeeResponse":
        data = cls.model_validate(emp)
        if emp.department:
            data.department = emp.department.name
        return data


class EmployeeWithAuth(EmployeeResponse):
    access_token:  str
    refresh_token: str
    token_type:    str = "bearer"


# ── Attendance ─────────────────────────────────────────────────────────────────

class CheckInRequest(BaseModel):
    notes: Optional[str] = None


class AttendanceUpdate(BaseModel):
    check_in:  Optional[datetime] = None
    check_out: Optional[datetime] = None
    status:    Optional[AttendanceStatusEnum] = None
    notes:     Optional[str] = None


class AttendanceResponse(OrmBase):
    id:            int
    employee_id:   int
    employee_name: Optional[str] = None
    date:          date
    check_in:      Optional[datetime]
    check_out:     Optional[datetime]
    status:        AttendanceStatusEnum
    work_hours:    float
    notes:         Optional[str]


# ── Leave ──────────────────────────────────────────────────────────────────────

class LeaveApplyRequest(BaseModel):
    leave_type: LeaveTypeEnum
    start_date: date
    end_date:   date
    reason:     str

    @model_validator(mode="after")
    def validate_dates(self):
        if self.start_date > self.end_date:
            raise ValueError("start_date must be before end_date")
        if self.start_date < date.today():
            raise ValueError("Cannot apply leave for past dates")
        return self


class LeaveReviewRequest(BaseModel):
    action:  LeaveStatusEnum
    comment: Optional[str] = None

    @field_validator("action")
    @classmethod
    def only_approve_reject(cls, v):
        if v not in (LeaveStatusEnum.APPROVED, LeaveStatusEnum.REJECTED):
            raise ValueError("action must be 'approved' or 'rejected'")
        return v


class LeaveResponse(OrmBase):
    id:             int
    employee_id:    int
    employee_name:  Optional[str] = None
    leave_type:     LeaveTypeEnum
    start_date:     date
    end_date:       date
    total_days:     Optional[int]
    reason:         str
    status:         LeaveStatusEnum
    reviewed_by:    Optional[int]
    reviewer_name:  Optional[str] = None
    review_comment: Optional[str]
    reviewed_at:    Optional[datetime]
    applied_at:     datetime


# ── Payroll ────────────────────────────────────────────────────────────────────

class PayrollCreate(BaseModel):
    employee_id:  int
    month:        int
    year:         int
    basic_salary: Decimal
    hra:          Decimal = Decimal("0")
    allowances:   Decimal = Decimal("0")
    deductions:   Decimal = Decimal("0")
    tax:          Decimal = Decimal("0")
    notes:        Optional[str] = None

    @field_validator("month")
    @classmethod
    def validate_month(cls, v):
        if not 1 <= v <= 12:
            raise ValueError("month must be between 1 and 12")
        return v


class PayrollUpdate(BaseModel):
    basic_salary: Optional[Decimal] = None
    hra:          Optional[Decimal] = None
    allowances:   Optional[Decimal] = None
    deductions:   Optional[Decimal] = None
    tax:          Optional[Decimal] = None
    notes:        Optional[str] = None


class MarkPaidRequest(BaseModel):
    payment_ref: Optional[str] = None


class BulkPayrollRequest(BaseModel):
    month: int
    year:  int


class PayrollResponse(OrmBase):
    id:           int
    employee_id:  int
    employee_name: Optional[str] = None
    month:        int
    year:         int
    basic_salary: Decimal
    hra:          Decimal
    allowances:   Decimal
    deductions:   Decimal
    tax:          Decimal
    net_salary:   Optional[Decimal]
    status:       PayrollStatusEnum
    paid_at:      Optional[datetime]
    payment_ref:  Optional[str]
    created_at:   datetime


# ── Pagination ─────────────────────────────────────────────────────────────────

class PaginatedResponse(BaseModel):
    total:    int
    page:     int
    per_page: int
    pages:    int
    items:    list
