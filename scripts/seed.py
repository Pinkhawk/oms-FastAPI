#!/usr/bin/env python3
"""
Seed script — creates default departments and a super admin.
Run: python scripts/seed.py
"""
import asyncio
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from dotenv import load_dotenv
load_dotenv()

from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker
from sqlalchemy import select

from app.core.config import settings
from app.core.database import Base
from app.core.security import hash_password
from app.models import Department, Employee, RoleEnum

engine = create_async_engine(settings.DATABASE_URL, echo=False)
AsyncSessionLocal = async_sessionmaker(bind=engine, expire_on_commit=False)

DEPARTMENTS = [
    {"name": "Engineering",     "description": "Software development and infrastructure"},
    {"name": "Human Resources", "description": "People operations and recruitment"},
    {"name": "Finance",         "description": "Accounting, payroll and budgeting"},
    {"name": "Operations",      "description": "Day-to-day business operations"},
    {"name": "Sales",           "description": "Revenue and client management"},
]

SUPER_ADMIN = {
    "first_name":    "Super",
    "last_name":     "Admin",
    "email":         "admin@office.com",
    "password":      "Admin@1234",
    "employee_code": "EMP-0001",
    "role":          RoleEnum.SUPER_ADMIN,
}


async def seed():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with AsyncSessionLocal() as db:
        # Departments
        for dept_data in DEPARTMENTS:
            exists = (await db.execute(
                select(Department).where(Department.name == dept_data["name"])
            )).scalar_one_or_none()
            if not exists:
                db.add(Department(**dept_data))
                print(f"  ✔ Department: {dept_data['name']}")

        await db.flush()

        # Super Admin
        exists = (await db.execute(
            select(Employee).where(Employee.email == SUPER_ADMIN["email"])
        )).scalar_one_or_none()

        if not exists:
            emp = Employee(
                first_name=SUPER_ADMIN["first_name"],
                last_name=SUPER_ADMIN["last_name"],
                email=SUPER_ADMIN["email"],
                employee_code=SUPER_ADMIN["employee_code"],
                role=SUPER_ADMIN["role"],
                password_hash=hash_password(SUPER_ADMIN["password"]),
            )
            db.add(emp)
            print(f"  ✔ Super Admin: {SUPER_ADMIN['email']} / {SUPER_ADMIN['password']}")

        await db.commit()
        print("\n✅ Seed complete!")

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(seed())
