from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from app.database import get_db
from app.auth import decode_access_token, token_is_revoked
from app.models.user import User, UserRole
from app.models.form import Form
from app.models.form_collaborator import FormCollaborator

security = HTTPBearer(auto_error=False)


async def get_authenticated_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(security),
    db: Session = Depends(get_db),
) -> User:
    if not credentials:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    payload = decode_access_token(credentials.credentials)
    if payload is None or token_is_revoked(db, payload):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired token")
    user = db.get(User, int(payload["sub"]))
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")
    if not user.is_active or user.deleted_at is not None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Akun user tidak aktif")
    return user


async def get_current_user(user: User = Depends(get_authenticated_user)) -> User:
    # Akun hasil register Google wajib atur kata sandi dulu sebelum pakai fitur lain.
    if user.password is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Atur kata sandi terlebih dahulu")
    return user


async def get_current_admin(
    user: User = Depends(get_current_user),
) -> User:
    if user.role != UserRole.admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin access required")
    return user


def is_form_collaborator(db: Session, form_id: int, user_id: int) -> bool:
    return db.query(FormCollaborator.id).filter(
        FormCollaborator.form_id == form_id,
        FormCollaborator.user_id == user_id,
    ).first() is not None


def can_access_form(db: Session, form: Form | None, user_id: int | None) -> bool:
    if not form or not user_id:
        return False
    if form.user_id == user_id:
        return True
    return is_form_collaborator(db, form.id, user_id)


def ensure_form_access(db: Session, form: Form | None, user: User, detail: str = "Anda tidak memiliki akses ke form ini") -> Form:
    if not form:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Form not found")
    if not can_access_form(db, form, user.id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)
    return form


def verify_form_owner(
    form_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Form:
    form = db.get(Form, form_id)
    if not form:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Form not found")
    if form.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You are not the owner of this form")
    return form


def verify_form_access(
    form_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Form:
    form = db.get(Form, form_id)
    return ensure_form_access(db, form, user)


async def get_optional_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(security),
    db: Session = Depends(get_db),
) -> User | None:
    if not credentials:
        return None
    payload = decode_access_token(credentials.credentials)
    if payload is None or token_is_revoked(db, payload):
        return None
    user = db.get(User, int(payload["sub"]))
    if not user or not user.is_active or user.deleted_at is not None or user.password is None:
        return None
    return user
