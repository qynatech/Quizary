from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import get_current_user, verify_form_access, verify_form_owner
from app.models.form import Form
from app.models.form_collaborator import FormCollaborator
from app.models.user import User
from app.realtime import hub
from app.schemas.form import CollaboratorInvite
from app.utils import file_url, fmt_dt, now_wib

router = APIRouter(tags=["collaborators"])


def _collab_item(collab: FormCollaborator, user: User, request: Request) -> dict:
    return {
        "user_id": user.id,
        "name": user.name,
        "email": user.email,
        "avatar": file_url(request, user.avatar),
        "created_at": fmt_dt(collab.created_at),
    }


@router.get("/forms/{form_id}/collaborators")
def list_collaborators(
    request: Request,
    form: Form = Depends(verify_form_access),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    owner = db.get(User, form.user_id)
    rows = (
        db.query(FormCollaborator, User)
        .join(User, User.id == FormCollaborator.user_id)
        .filter(FormCollaborator.form_id == form.id)
        .order_by(FormCollaborator.created_at.asc(), FormCollaborator.id.asc())
        .all()
    )
    return {
        "is_owner": form.user_id == user.id,
        "owner": {
            "user_id": owner.id,
            "name": owner.name,
            "email": owner.email,
            "avatar": file_url(request, owner.avatar),
        } if owner else None,
        "data": [_collab_item(c, u, request) for c, u in rows],
    }


@router.post("/forms/{form_id}/collaborators", status_code=201)
def add_collaborator(
    request: Request,
    body: CollaboratorInvite,
    form: Form = Depends(verify_form_owner),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    target = (
        db.query(User)
        .filter(func.lower(User.email) == body.email, User.deleted_at.is_(None), User.is_active.is_(True))
        .first()
    )
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Email belum terdaftar")
    if target.id == form.user_id:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Pengguna ini sudah memiliki akses")
    exists = db.query(FormCollaborator.id).filter(
        FormCollaborator.form_id == form.id,
        FormCollaborator.user_id == target.id,
    ).first()
    if exists:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Pengguna sudah menjadi collaborator")

    collab = FormCollaborator(form_id=form.id, user_id=target.id, created_at=now_wib())
    db.add(collab)
    db.commit()
    db.refresh(collab)
    hub.emit_user_event_nowait(target.id, {
        "type": "forms.changed",
        "action": "added",
        "form_id": form.id,
        "actor_name": user.name,
    })
    return _collab_item(collab, target, request)


@router.delete("/forms/{form_id}/collaborators/{user_id}")
def remove_collaborator(
    form_id: int,
    user_id: int,
    form: Form = Depends(verify_form_owner),
    db: Session = Depends(get_db),
):
    collab = db.query(FormCollaborator).filter(
        FormCollaborator.form_id == form_id,
        FormCollaborator.user_id == user_id,
    ).first()
    if not collab:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Collaborator tidak ditemukan")
    db.delete(collab)
    db.commit()
    hub.emit_form_removed_nowait(form_id, user_id)
    return {"message": "Collaborator dihapus"}
