import pytest
import pytest_asyncio
from httpx import AsyncClient, ASGITransport
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession

from app.main import app
from app.core.database import Base, get_db

# ── Test DB (SQLite in-memory) ─────────────────────────────────────────────────
TEST_DB_URL = "sqlite+aiosqlite:///:memory:"

test_engine = create_async_engine(TEST_DB_URL, connect_args={"check_same_thread": False})
TestSession  = async_sessionmaker(bind=test_engine, expire_on_commit=False)


async def override_get_db():
    async with TestSession() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


@pytest_asyncio.fixture(scope="session", autouse=True)
async def setup_db():
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)


@pytest_asyncio.fixture
async def client():
    app.dependency_overrides[get_db] = override_get_db
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac
    app.dependency_overrides.clear()


# ── Helpers ────────────────────────────────────────────────────────────────────

async def register_and_login(client, email="test@office.com", role="super_admin"):
    await client.post("/api/v1/auth/register", json={
        "first_name": "Test", "last_name": "User",
        "email": email, "password": "Test@1234",
        "employee_code": f"TST-{email[:3].upper()}", "role": role,
    })
    resp = await client.post("/api/v1/auth/login", json={"email": email, "password": "Test@1234"})
    return resp.json()["access_token"]


# ── Health ─────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_health(client):
    resp = await client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


# ── Auth ───────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_register(client):
    resp = await client.post("/api/v1/auth/register", json={
        "first_name": "Jane", "last_name": "Doe",
        "email": "jane@office.com", "password": "Jane@1234",
        "employee_code": "EMP-002",
    })
    assert resp.status_code == 201
    data = resp.json()
    assert "access_token" in data
    assert data["employee"]["email"] == "jane@office.com"


@pytest.mark.asyncio
async def test_register_duplicate_email(client):
    payload = {"first_name": "A", "last_name": "B", "email": "dup@office.com",
               "password": "Dup@1234", "employee_code": "EMP-DUP"}
    await client.post("/api/v1/auth/register", json=payload)
    payload["employee_code"] = "EMP-DUP2"
    resp = await client.post("/api/v1/auth/register", json=payload)
    assert resp.status_code == 409


@pytest.mark.asyncio
async def test_login_success(client):
    await client.post("/api/v1/auth/register", json={
        "first_name": "Login", "last_name": "User",
        "email": "login@office.com", "password": "Login@1234",
        "employee_code": "EMP-LOGIN",
    })
    resp = await client.post("/api/v1/auth/login", json={"email": "login@office.com", "password": "Login@1234"})
    assert resp.status_code == 200
    assert "access_token" in resp.json()


@pytest.mark.asyncio
async def test_login_wrong_password(client):
    resp = await client.post("/api/v1/auth/login", json={"email": "login@office.com", "password": "wrong"})
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_me(client):
    token = await register_and_login(client, "me@office.com")
    resp  = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    assert resp.json()["email"] == "me@office.com"


@pytest.mark.asyncio
async def test_logout(client):
    token = await register_and_login(client, "logout@office.com")
    resp  = await client.post("/api/v1/auth/logout", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200


# ── Departments ────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_create_department(client):
    token = await register_and_login(client, "admin_dept@office.com", "super_admin")
    resp  = await client.post("/api/v1/departments/",
        json={"name": "Engineering", "description": "Dev team"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 201
    assert resp.json()["department"]["name"] == "Engineering"


@pytest.mark.asyncio
async def test_list_departments(client):
    token = await register_and_login(client, "emp_dept@office.com", "employee")
    resp  = await client.get("/api/v1/departments/", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    assert "departments" in resp.json()


# ── Attendance ─────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_check_in(client):
    token = await register_and_login(client, "checkin@office.com")
    resp  = await client.post("/api/v1/attendance/check-in",
        json={}, headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code in (200, 201, 400)


@pytest.mark.asyncio
async def test_my_attendance(client):
    token = await register_and_login(client, "myatt@office.com")
    resp  = await client.get("/api/v1/attendance/my", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    assert "records" in resp.json()


# ── Leaves ─────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_apply_leave(client):
    from datetime import date, timedelta
    token = await register_and_login(client, "leave@office.com")
    start = (date.today() + timedelta(days=5)).isoformat()
    end   = (date.today() + timedelta(days=7)).isoformat()
    resp  = await client.post("/api/v1/leaves/apply",
        json={"leave_type": "casual", "start_date": start, "end_date": end, "reason": "Personal"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 201
    assert resp.json()["leave"]["total_days"] == 3


@pytest.mark.asyncio
async def test_my_leaves(client):
    token = await register_and_login(client, "myleave@office.com")
    resp  = await client.get("/api/v1/leaves/my", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    assert "leaves" in resp.json()


# ── Payroll ────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_my_payslips(client):
    token = await register_and_login(client, "payroll@office.com")
    resp  = await client.get("/api/v1/payroll/my", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    assert "payslips" in resp.json()
