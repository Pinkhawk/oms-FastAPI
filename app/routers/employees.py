from math import ceil
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func

from app.core.database import get_db
from app.core.security import hash_password, get_current_user_payload
from app.core.rbac import require_min_role, require_roles
from app.core.redis import cache_get, cache_set, cache_delete_pattern
from app.models import Employee, RoleEnum
from app.schemas import EmployeeCreate, EmployeeUpdate, EmployeeResponse

router = APIRouter(prefix="/employees", tags=["Employees"])
CACHE_TTL = 120


@router.get("/", summary="List all employees (HR+)")
async def list_employees(
    page:          int = Query(1, ge=1),
    per_page:      int = Query(20, ge=1, le=100),
    department_id: int | None = Query(None),
    role:          RoleEnum | None = Query(None),
    is_active:     bool = Query(True),
    db:            AsyncSession = Depends(get_db),
    _:             dict = Depends(require_min_role("hr")),
):
    """Paginated list of employees with optional filters. Requires HR role or above."""
    cache_key = f"employees:list:{page}:{per_page}:{department_id}:{role}:{is_active}"
    cached = await cache_get(cache_key)
    if cached:
        return cached

    q = select(Employee).where(Employee.is_active == is_active)
    if department_id: q = q.where(Employee.department_id == department_id)
    if role:          q = q.where(Employee.role == role)

    total = (await db.execute(select(func.count()).select_from(q.subquery()))).scalar_one()
    emps  = (await db.execute(q.offset((page - 1) * per_page).limit(per_page))).scalars().all()

    result = {
        "employees": [EmployeeResponse.model_validate(e).model_dump(mode="json") for e in emps],
        "total":     total,
        "page":      page,
        "per_page":  per_page,
        "pages":     ceil(total / per_page) if total else 1,
    }
    await cache_set(cache_key, result, CACHE_TTL)
    return result


@router.get("/{employee_id}", response_model=EmployeeResponse, summary="Get employee by ID")
async def get_employee(
    employee_id: int,
    db:          AsyncSession = Depends(get_db),
    payload:     dict = Depends(get_current_user_payload),
):
    """Returns employee details. Employees can only view their own profile."""
    current_id  = int(payload["sub"])
    current_role = payload.get("role", "employee")

    from app.core.rbac import ROLE_HIERARCHY
    if current_id != employee_id and ROLE_HIERARCHY.get(current_role, 0) < ROLE_HIERARCHY.get("hr", 0):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Access denied")

    cache_key = f"employees:{employee_id}"
    cached = await cache_get(cache_key)
    if cached:
        return cached

    emp = await db.get(Employee, employee_id)
    if not emp:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Employee not found")

    result = EmployeeResponse.model_validate(emp).model_dump(mode="json")
    await cache_set(cache_key, result, CACHE_TTL)
    return result


@router.post("/", status_code=status.HTTP_201_CREATED, summary="Create employee (HR+)")
async def create_employee(
    body: EmployeeCreate,
    db:   AsyncSession = Depends(get_db),
    _:    dict = Depends(require_min_role("hr")),
):
    """Create a new employee. Requires HR role or above."""
    if (await db.execute(select(Employee).where(Employee.email == body.email))).scalar_one_or_none():
        raise HTTPException(status.HTTP_409_CONFLICT, "Email already exists")
    if (await db.execute(select(Employee).where(Employee.employee_code == body.employee_code))).scalar_one_or_none():
        raise HTTPException(status.HTTP_409_CONFLICT, "Employee code already exists")

    from datetime import date
    emp = Employee(
        first_name=body.first_name, last_name=body.last_name,
        email=body.email, employee_code=body.employee_code,
        phone=body.phone, role=body.role,
        department_id=body.department_id, designation=body.designation,
        date_of_joining=body.date_of_joining or date.today(),
        date_of_birth=body.date_of_birth, address=body.address,
        password_hash=hash_password(body.password) if body.password else None,
    )
    db.add(emp)
    await db.flush()
    await db.refresh(emp)
    await cache_delete_pattern("employees:list:*")
    return {"message": "Employee created", "employee": EmployeeResponse.model_validate(emp)}


@router.put("/{employee_id}", response_model=dict, summary="Update employee")
async def update_employee(
    employee_id: int,
    body:        EmployeeUpdate,
    db:          AsyncSession = Depends(get_db),
    payload:     dict = Depends(get_current_user_payload),
):
    """Update employee details. Employees can edit their own basic info; HR+ can change role/department."""
    current_id   = int(payload["sub"])
    current_role = payload.get("role", "employee")
    from app.core.rbac import ROLE_HIERARCHY

    if current_id != employee_id and ROLE_HIERARCHY.get(current_role, 0) < ROLE_HIERARCHY.get("hr", 0):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Access denied")

    emp = await db.get(Employee, employee_id)
    if not emp:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Employee not found")

    basic = ["first_name", "last_name", "phone", "designation", "address", "date_of_birth"]
    for field in basic:
        val = getattr(body, field)
        if val is not None:
            setattr(emp, field, val)

    if ROLE_HIERARCHY.get(current_role, 0) >= ROLE_HIERARCHY.get("hr", 0):
        if body.department_id is not None: emp.department_id = body.department_id
        if body.role is not None:          emp.role          = body.role
        if body.is_active is not None:     emp.is_active     = body.is_active

    if body.password:
        emp.password_hash = hash_password(body.password)

    await db.flush()
    await db.refresh(emp)
    await cache_delete_pattern(f"employees:{employee_id}")
    await cache_delete_pattern("employees:list:*")
    return {"message": "Employee updated", "employee": EmployeeResponse.model_validate(emp)}


@router.delete("/{employee_id}", summary="Deactivate employee (Admin+)")
async def delete_employee(
    employee_id: int,
    db:          AsyncSession = Depends(get_db),
    _:           dict = Depends(require_roles("admin", "super_admin")),
):
    """Soft-delete (deactivate) an employee. Requires Admin role."""
    emp = await db.get(Employee, employee_id)
    if not emp:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Employee not found")

    emp.is_active = False
    await cache_delete_pattern(f"employees:{employee_id}")
    await cache_delete_pattern("employees:list:*")
    return {"message": f"Employee {emp.full_name} deactivated"}
