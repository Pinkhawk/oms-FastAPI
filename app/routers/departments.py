from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.core.database import get_db
from app.core.rbac import require_roles, require_min_role
from app.core.redis import cache_get, cache_set, cache_delete_pattern
from app.models import Department, Employee
from app.schemas import DepartmentCreate, DepartmentUpdate, DepartmentResponse

router = APIRouter(prefix="/departments", tags=["Departments"])
CACHE_TTL = 300


@router.get("/", summary="List all departments")
async def list_departments(
    db: AsyncSession = Depends(get_db),
    _:  dict = Depends(require_min_role("employee")),
):
    """Returns all departments with employee count."""
    cached = await cache_get("departments:all")
    if cached:
        return cached

    depts = (await db.execute(select(Department))).scalars().all()
    result = {
        "departments": [DepartmentResponse.model_validate(d).model_dump(mode="json") for d in depts],
        "total": len(depts),
    }
    await cache_set("departments:all", result, CACHE_TTL)
    return result


@router.get("/{dept_id}", response_model=dict, summary="Get department with employees")
async def get_department(
    dept_id: int,
    db:      AsyncSession = Depends(get_db),
    _:       dict = Depends(require_min_role("employee")),
):
    dept = await db.get(Department, dept_id)
    if not dept:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Department not found")

    emps = (await db.execute(
        select(Employee).where(Employee.department_id == dept_id, Employee.is_active == True)
    )).scalars().all()

    return {
        **DepartmentResponse.model_validate(dept).model_dump(mode="json"),
        "employee_count": len(emps),
        "employees": [{"id": e.id, "full_name": e.full_name, "designation": e.designation} for e in emps],
    }


@router.post("/", status_code=status.HTTP_201_CREATED, summary="Create department (Admin+)")
async def create_department(
    body: DepartmentCreate,
    db:   AsyncSession = Depends(get_db),
    _:    dict = Depends(require_roles("admin", "super_admin")),
):
    if (await db.execute(select(Department).where(Department.name == body.name))).scalar_one_or_none():
        raise HTTPException(status.HTTP_409_CONFLICT, "Department name already exists")

    dept = Department(name=body.name, description=body.description, manager_id=body.manager_id)
    db.add(dept)
    await db.flush()
    await db.refresh(dept)
    await cache_delete_pattern("departments:*")
    return {"message": "Department created", "department": DepartmentResponse.model_validate(dept)}


@router.put("/{dept_id}", summary="Update department (Admin+)")
async def update_department(
    dept_id: int,
    body:    DepartmentUpdate,
    db:      AsyncSession = Depends(get_db),
    _:       dict = Depends(require_roles("admin", "super_admin")),
):
    dept = await db.get(Department, dept_id)
    if not dept:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Department not found")

    if body.name and body.name != dept.name:
        existing = (await db.execute(select(Department).where(Department.name == body.name))).scalar_one_or_none()
        if existing:
            raise HTTPException(status.HTTP_409_CONFLICT, "Department name already taken")
        dept.name = body.name

    if body.description is not None: dept.description = body.description
    if body.manager_id  is not None:
        if body.manager_id and not await db.get(Employee, body.manager_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Manager employee not found")
        dept.manager_id = body.manager_id

    await db.flush()
    await db.refresh(dept)
    await cache_delete_pattern("departments:*")
    return {"message": "Department updated", "department": DepartmentResponse.model_validate(dept)}


@router.delete("/{dept_id}", summary="Delete department (Super Admin only)")
async def delete_department(
    dept_id: int,
    db:      AsyncSession = Depends(get_db),
    _:       dict = Depends(require_roles("super_admin")),
):
    dept = await db.get(Department, dept_id)
    if not dept:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Department not found")

    active_count = len((await db.execute(
        select(Employee).where(Employee.department_id == dept_id, Employee.is_active == True)
    )).scalars().all())

    if active_count > 0:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Cannot delete department with active employees")

    await db.delete(dept)
    await cache_delete_pattern("departments:*")
    return {"message": f"Department '{dept.name}' deleted"}
