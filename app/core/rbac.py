from fastapi import Depends, HTTPException, status
from app.core.security import get_current_user_payload

ROLE_HIERARCHY = {
    "employee":    0,
    "manager":     1,
    "hr":          2,
    "admin":       3,
    "super_admin": 4,
}


def require_roles(*roles: str):
    """Allow only if user's role is in the given list."""
    async def dependency(payload: dict = Depends(get_current_user_payload)):
        if payload.get("role") not in roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Access denied. Required roles: {list(roles)}"
            )
        return payload
    return dependency


def require_min_role(min_role: str):
    """Allow if user's role is at least min_role level."""
    async def dependency(payload: dict = Depends(get_current_user_payload)):
        user_level = ROLE_HIERARCHY.get(payload.get("role", "employee"), 0)
        min_level  = ROLE_HIERARCHY.get(min_role, 0)
        if user_level < min_level:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Minimum role required: {min_role}"
            )
        return payload
    return dependency


def require_self_or_roles(*roles: str):
    """Allow if accessing own resource OR user has one of the given roles."""
    async def dependency(employee_id: int, payload: dict = Depends(get_current_user_payload)):
        current_id = int(payload["sub"])
        if current_id == employee_id:
            return payload
        if payload.get("role") in roles:
            return payload
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied"
        )
    return dependency
