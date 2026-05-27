from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware

from app.core.config import settings
from app.core.database import create_tables
from app.core.telemetry import setup_telemetry

from app.routers import auth, employees, departments, attendance, leaves, payroll


# ── Rate Limiter ───────────────────────────────────────────────────────────────
limiter = Limiter(key_func=get_remote_address, default_limits=["200/day", "50/hour"])


# ── Lifespan ───────────────────────────────────────────────────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI):
    await create_tables()
    yield


# ── App ────────────────────────────────────────────────────────────────────────
app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    description="""
## OfficePulse — Office Management REST API

Built with **FastAPI** + PostgreSQL + Redis + Celery

### Features
- 🔐 JWT Authentication + Google OAuth + RBAC
- 👥 Employee & Department management
- 🕐 Attendance tracking (check-in / check-out)
- 🏖️ Leave management with approval workflow
- 💰 Payroll CRUD with async bulk processing
- ⚡ Redis caching
- 📊 OpenTelemetry observability
- 🚦 Rate limiting
    """,
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
    lifespan=lifespan,
)

# ── Middleware ─────────────────────────────────────────────────────────────────
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(SlowAPIMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── OpenTelemetry ──────────────────────────────────────────────────────────────
setup_telemetry(app)

# ── Validation error handler ───────────────────────────────────────────────────
@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    errors = [{"field": ".".join(str(l) for l in e["loc"]), "msg": e["msg"]} for e in exc.errors()]
    return JSONResponse(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        content={"error": "Validation failed", "details": errors})


# ── Routers ────────────────────────────────────────────────────────────────────
PREFIX = "/api/v1"
app.include_router(auth.router,        prefix=PREFIX)
app.include_router(employees.router,   prefix=PREFIX)
app.include_router(departments.router, prefix=PREFIX)
app.include_router(attendance.router,  prefix=PREFIX)
app.include_router(leaves.router,      prefix=PREFIX)
app.include_router(payroll.router,     prefix=PREFIX)


# ── Health ─────────────────────────────────────────────────────────────────────
@app.get("/health", tags=["Health"], summary="Health check")
async def health():
    return {"status": "ok", "service": settings.APP_NAME, "version": settings.APP_VERSION}


@app.get("/", include_in_schema=False)
async def root():
    return {"message": f"Welcome to {settings.APP_NAME}", "docs": "/docs"}
