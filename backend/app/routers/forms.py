import os
import re
import secrets
import shutil
import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, or_
from sqlalchemy.orm import Session, selectinload

from app.database import get_db
from app.dependencies import get_current_user, verify_form_owner, verify_form_access
from app.models.form import Form, FormStatus, FormType, SubmissionLimit, ScoringMode
from app.models.form_category import FormCategory
from app.models.form_collaborator import FormCollaborator
from app.models.question import Question, QuestionType, Section
from app.models.question_option import QuestionOption
from app.models.image import Image
from app.models.submission import Submission, SubmissionStatus
from app.models.answer import Answer
from app.models.user import User
from app.services.points import distribute_quiz_points
from app.utils import UPLOAD_DIR, file_url, fmt_dt, now_wib, _delete_file
from app.realtime import hub
from app.schemas.form import (
    BatchPointsUpdate,
    FormBulkCategoryRequest,
    FormBulkDeleteRequest,
    FormCreate,
    FormListItem,
    FormListResponse,
    FormPublishRequest,
    FormPublishResponse,
    FormUpdate,
)

router = APIRouter(tags=["forms"])


def _generate_short_code(db: Session) -> str:
    # token_urlsafe(8) ≈ 64 bit entropy — mencegah enumerasi kode form
    # (draft tetap rahasia lewat keamanan kode, bukan auth).
    while True:
        code = secrets.token_urlsafe(8).replace("-", "A").replace("_", "B").upper()
        if not db.query(Form).filter(Form.short_code == code).first():
            return code


def _parse_enum(val: str, enum_cls, field_name: str):
    try:
        return enum_cls(val)
    except ValueError:
        valid = [e.value for e in enum_cls]
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"{field_name} must be one of: {', '.join(valid)}",
        )


def _apply_setting_chain(update_data: dict, form: Form) -> dict:
    """Auto-coerce dependent settings so the creator never has to babysit them:
    is_restricted=true  ⇒ submission_limit='once'
    submission_limit='once' ⇒ require_login=true
    """
    if update_data.get("is_restricted", form.is_restricted):
        update_data["submission_limit"] = "once"
    if update_data.get("submission_limit", form.submission_limit) == "once":
        update_data["require_login"] = True
    return update_data


def _ensure_publishable(form: Form, db: Session) -> None:
    """A form can only be published if it has at least 1 question.
    Quiz forms wajib punya timer (per menit) sebelum bisa dipublikasikan."""
    if db.query(Question).filter(Question.form_id == form.id, Question.is_deleted.is_(False)).count() == 0:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Form must have at least 1 question before publishing",
        )
    if form.type == FormType.quiz and not form.timer_seconds:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Quiz harus memiliki waktu pengerjaan (timer) sebelum dipublikasikan",
        )
    # Jadwal lampau = form langsung tutup saat publish. Tolak agar creator
    # sadar jamnya salah (jam device/timezone ngaco) sebelum responden masuk.
    if form.ends_at and form.ends_at <= now_wib():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Waktu tutup sudah lewat — perbarui jadwal sebelum mempublikasikan",
        )


def _verify_category(db: Session, category_id: int | None, user_id: int) -> FormCategory | None:
    if category_id is None:
        return None
    cat = db.get(FormCategory, category_id)
    if not cat:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Kategori tidak ditemukan")
    if cat.user_id != user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Anda bukan pemilik kategori ini")
    return cat


def _next_form_timestamp(form: Form):
    now = now_wib()
    # MySQL DATETIME truncates microseconds; keep updated_at_token strictly
    # increasing so rapid consecutive saves still reject stale clients.
    if form.updated_at and now.replace(microsecond=0) <= form.updated_at.replace(microsecond=0):
        return form.updated_at.replace(microsecond=0) + timedelta(seconds=1)
    return now


def _form_dict(form: Form, request: Request, db: Session | None = None, access_role: str = "owner") -> dict:
    """Serialize a Form ORM object to a dict with datetime strings and full banner URL."""
    cat = None
    if form.category_id:
        try:
            # try relationship if session still open
            if hasattr(form, "category") and form.category:
                cat = {"id": form.category.id, "name": form.category.name, "color": form.category.color}
            elif db is not None:
                c = db.get(FormCategory, form.category_id)
                if c:
                    cat = {"id": c.id, "name": c.name, "color": c.color}
            else:
                cat = {"id": form.category_id, "name": None, "color": None}
        except Exception:
            cat = {"id": form.category_id, "name": None, "color": None}
        # ensure we never return name=None if we could fetch
        if cat and cat.get("name") is None and db is not None:
            c = db.get(FormCategory, form.category_id)
            if c:
                cat = {"id": c.id, "name": c.name, "color": c.color}
    return {
        "id": form.id,
        "title": form.title,
        "description": form.description,
        "type": form.type.value,
        "display_style": form.display_style.value if form.display_style else "card",
        "status": form.status.value,
        "short_code": form.short_code,
        "require_login": form.require_login,
        "theme_color": form.theme_color,
        "banner_path": file_url(request, form.banner_path),
        "thank_you_message": form.thank_you_message,
        "timer_seconds": form.timer_seconds,
        "starts_at": fmt_dt(form.starts_at),
        "ends_at": fmt_dt(form.ends_at),
        "shuffle_questions": form.shuffle_questions,
        "shuffle_options": form.shuffle_options,
        "submission_limit": form.submission_limit.value,
        "show_leaderboard": form.show_leaderboard,
        "is_restricted": form.is_restricted,
        "show_in_history": form.show_in_history,
        "reveal_score": form.reveal_score,
        "reveal_answers": form.reveal_answers,
        "scoring_mode": form.scoring_mode.value if form.scoring_mode else "auto",
        "category_id": form.category_id if access_role == "owner" else None,
        "category": cat if access_role == "owner" else None,
        "access_role": access_role,
        "created_at": fmt_dt(form.created_at),
        "updated_at": fmt_dt(form.updated_at),
        "updated_at_token": form.updated_at.isoformat() if form.updated_at else None,
        # Jam server (WIB) — acuan validasi jadwal di background, tidak ditampilkan.
        "server_now": fmt_dt(now_wib()),
    }


# ── GET /forms ────────────────────────────────────────────────────────────────

@router.get("/forms", response_model=FormListResponse)
def list_forms(
    request: Request,
    status_filter: str | None = Query(None, alias="status"),
    type_filter: str | None = Query(None, alias="type"),
    category_id: int | None = Query(None, ge=0),
    sort: str = Query("recent", regex="^(recent|created|title)$"),
    page: int = Query(1, ge=1),
    per_page: int = Query(10, ge=1, le=100),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    collab_form_ids = db.query(FormCollaborator.form_id).filter(FormCollaborator.user_id == user.id)
    q = db.query(Form).filter(or_(Form.user_id == user.id, Form.id.in_(collab_form_ids)))
    if status_filter:
        if status_filter not in FormStatus.__members__:
            raise HTTPException(status_code=422, detail="status must be draft, published, or closed")
        q = q.filter(Form.status == FormStatus[status_filter])
    if type_filter:
        if type_filter not in FormType.__members__:
            raise HTTPException(status_code=422, detail="type must be form or quiz")
        q = q.filter(Form.type == FormType[type_filter])
    if category_id is not None:
        # Kategori milik owner; form kolaborasi tidak punya kategori di sisi collaborator.
        q = q.filter(Form.user_id == user.id)
        # 0 means uncategorized (category_id IS NULL) — optional support via -1
        if category_id == 0:
            q = q.filter(Form.category_id.is_(None))
        else:
            # validate category belongs to user (404 if alien, but filter hides)
            cat = db.get(FormCategory, category_id)
            if not cat or cat.user_id != user.id:
                # return empty而不是 404, so filtering doesn't leak existence
                return FormListResponse(data=[], meta={"total": 0, "page": page, "per_page": per_page})
            q = q.filter(Form.category_id == category_id)

    total = q.count()
    if sort == "recent":
        # Terakhir dibuka / diupdate / dibuat
        sort_expr = func.coalesce(Form.last_opened_at, Form.updated_at, Form.created_at).desc()
    elif sort == "title":
        sort_expr = Form.title.asc()
    else:
        sort_expr = Form.created_at.desc()

    forms = q.order_by(sort_expr).offset((page - 1) * per_page).limit(per_page).all()

    # Hitungan soal per form — satu query GROUP BY, dipetakan ke card list.
    counts: dict[int, int] = {}
    resp_counts: dict[int, int] = {}
    cat_map: dict[int, FormCategory] = {}
    if forms:
        rows = (
            db.query(Question.form_id, func.count(Question.id))
            .filter(Question.form_id.in_([f.id for f in forms]), Question.is_deleted.is_(False))
            .group_by(Question.form_id)
            .all()
        )
        counts = {fid: n for fid, n in rows}
        # Responden = submission yang sudah masuk (bukan in_progress) — GROUP BY
        # yang sama supaya list 20 card tetap 2 query tambahan, bukan N+1.
        sub_rows = (
            db.query(Submission.form_id, func.count(Submission.id))
            .filter(
                Submission.form_id.in_([f.id for f in forms]),
                Submission.status != SubmissionStatus.in_progress,
            )
            .group_by(Submission.form_id)
            .all()
        )
        resp_counts = {fid: n for fid, n in sub_rows}
        cat_ids = {f.category_id for f in forms if f.category_id}
        if cat_ids:
            cats = db.query(FormCategory).filter(FormCategory.id.in_(cat_ids)).all()
            cat_map = {c.id: c for c in cats}

    collab_ids: set[int] = set()
    if forms:
        collab_ids = {
            row[0]
            for row in db.query(FormCollaborator.form_id)
            .filter(FormCollaborator.user_id == user.id, FormCollaborator.form_id.in_([f.id for f in forms]))
            .all()
        }
    data = []
    for f in forms:
        role = "owner" if f.user_id == user.id else ("collaborator" if f.id in collab_ids else "owner")
        is_owner = role == "owner"
        data.append(
            FormListItem.model_validate(f).model_copy(update={
                "question_count": counts.get(f.id, 0),
                "respondent_count": resp_counts.get(f.id, 0),
                "banner_path": file_url(request, f.banner_path),
                "access_role": role,
                "category_id": f.category_id if is_owner else None,
                "category": (
                    {"id": cat_map[f.category_id].id, "name": cat_map[f.category_id].name, "color": cat_map[f.category_id].color}
                    if is_owner and f.category_id and f.category_id in cat_map
                    else None
                ),
            })
        )
    return FormListResponse(
        data=data,
        meta={"total": total, "page": page, "per_page": per_page},
    )


# ── POST /forms ───────────────────────────────────────────────────────────────

@router.post("/forms", status_code=201)
def create_form(
    request: Request,
    body: FormCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    now = now_wib()
    if body.category_id is not None:
        _verify_category(db, body.category_id, user.id)
    settings = _apply_setting_chain(
        {"is_restricted": body.is_restricted, "submission_limit": body.submission_limit, "require_login": body.require_login},
        Form(is_restricted=body.is_restricted, submission_limit=body.submission_limit),
    )
    form = Form(
        user_id=user.id,
        title=body.title,
        description=body.description,
        type=_parse_enum(body.type, FormType, "type"),
        require_login=settings["require_login"],
        submission_limit=_parse_enum(settings["submission_limit"], SubmissionLimit, "submission_limit"),
        show_leaderboard=body.show_leaderboard,
        is_restricted=settings["is_restricted"],
        show_in_history=body.show_in_history,
        reveal_score=body.reveal_score,
        reveal_answers=body.reveal_answers,
        scoring_mode=_parse_enum(body.scoring_mode, ScoringMode, "scoring_mode"),
        timer_seconds=body.timer_seconds,
        category_id=body.category_id,
        short_code=_generate_short_code(db),
        created_at=now,
        updated_at=now,
    )
    db.add(form)
    db.flush()
    # Section default langsung tersedia — memudahkan grup cerita & pengelompokan soal.
    db.add(Section(form_id=form.id, title="Section 1", order_index=0, created_at=now))
    db.commit()
    db.refresh(form)
    return _form_dict(form, request, db)


# ── DELETE /forms (bulk) ──────────────────────────────────────────────────────

def _delete_form_files(form: Form, db: Session) -> None:
    """Hapus file di disk milik 1 form (banner, gambar soal/opsi, file jawaban).
    Baris DB hilang via cascade / db.delete oleh pemanggil."""
    _delete_file(form.banner_path)
    questions = db.query(Question).filter(Question.form_id == form.id, Question.is_deleted.is_(False)).all()
    for q in questions:
        for img in db.query(Image).filter(Image.question_id == q.id).all():
            _delete_file(img.path)
        for opt in db.query(QuestionOption).filter(QuestionOption.question_id == q.id).all():
            for img in db.query(Image).filter(Image.option_id == opt.id).all():
                _delete_file(img.path)
    file_answers = (
        db.query(Answer.answer_file)
        .join(Submission, Answer.submission_id == Submission.id)
        .filter(Submission.form_id == form.id, Answer.answer_file.isnot(None))
        .all()
    )
    for (path,) in file_answers:
        _delete_file(path)


@router.delete("/forms")
def bulk_delete_forms(
    body: FormBulkDeleteRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Bulk-delete formulir milik sendiri. Id asing / tidak ada diabaikan —
    respons berisi jumlah yang benar-benar terhapus."""
    forms = db.query(Form).filter(Form.user_id == user.id, Form.id.in_(body.form_ids)).all()
    deleted_ids = [f.id for f in forms]
    collab_pairs = (
        db.query(FormCollaborator.form_id, FormCollaborator.user_id)
        .filter(FormCollaborator.form_id.in_(deleted_ids))
        .all()
        if deleted_ids else []
    )
    for form in forms:
        _delete_form_files(form, db)
        db.delete(form)
    db.commit()
    client_id = request.headers.get("X-Client-Id")
    for fid in deleted_ids:
        hub.emit_form_event_nowait(fid, user.id, user.name, action="deleted", scope="form", client_id=client_id)
    for fid, uid in collab_pairs:
        hub.emit_form_removed_nowait(fid, uid)
    return {"deleted": len(forms), "message": f"{len(forms)} formulir berhasil dihapus"}


# ── PATCH /forms/category (bulk pindah kategori) ──────────────────────────────

@router.patch("/forms/category")
def bulk_move_category(
    body: FormBulkCategoryRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Pindahkan banyak formulir ke 1 kategori (null = keluarkan).
    Id asing / tidak ada diabaikan."""
    cat = _verify_category(db, body.category_id, user.id)
    forms = db.query(Form).filter(Form.user_id == user.id, Form.id.in_(body.form_ids)).all()
    for form in forms:
        form.category_id = body.category_id
        form.updated_at = _next_form_timestamp(form)
    moved_ids = [f.id for f in forms]
    db.commit()
    client_id = request.headers.get("X-Client-Id")
    for fid in moved_ids:
        hub.emit_form_event_nowait(fid, user.id, user.name, action="changed", scope="form", client_id=client_id)
    if body.category_id is None:
        return {"moved": len(forms), "message": f"{len(forms)} formulir dikeluarkan dari kategori"}
    return {"moved": len(forms), "message": f"{len(forms)} formulir dipindahkan ke {cat.name}"}


# ── GET /forms/{id} ──────────────────────────────────────────────────────

@router.get("/forms/{form_id}")
def get_form(
    request: Request,
    form: Form = Depends(verify_form_access),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    form.last_opened_at = now_wib()
    db.commit()
    db.refresh(form)
    role = "owner" if form.user_id == user.id else "collaborator"
    return _form_dict(form, request, db, access_role=role)


# ── PUT /forms/{form_id} ──────────────────────────────────────────────────────

@router.put("/forms/{form_id}")
def update_form(
    request: Request,
    body: FormUpdate,
    form: Form = Depends(verify_form_access),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    update_data = body.model_dump(exclude_unset=True)
    expected_token = update_data.pop("expected_updated_at", None)
    if expected_token is not None:
        current_token = form.updated_at.isoformat() if form.updated_at else None
        if expected_token != current_token:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Form telah diubah oleh pengguna lain. Muat ulang untuk melihat perubahan terbaru.",
            )
    if "category_id" in update_data and form.user_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Hanya pemilik form yang dapat mengubah kategori",
        )
    update_data = _apply_setting_chain(update_data, form)
    will_publish = (
        update_data.get("status") == "published"
        and form.status.value != "published"
    )

    if "type" in update_data:
        new_type = _parse_enum(update_data["type"], FormType, "type")
        if new_type != form.type:
            form.type = new_type  # set first so helpers/distribute see the new type
            if new_type == FormType.quiz:
                # A form converted into quiz starts with the canonical 100-point
                # pool; creator can switch to manual after conversion.
                form.scoring_mode = ScoringMode.auto
                _prepare_quiz_after_form_conversion(form.id, db)
            else:
                _clear_correct_after_quiz_conversion(form.id, db)
                # Form → quiz balik: setelan khusus quiz di-nonaktifkan,
                # supaya user tidak perlu kembali ke mode quiz untuk meresetnya.
                # timer_seconds TIDAK di-reset — time limit berlaku untuk kedua tipe.
                if "show_leaderboard" not in update_data:
                    update_data["show_leaderboard"] = False
                if "is_restricted" not in update_data:
                    update_data["is_restricted"] = False

    # category validation
    if "category_id" in update_data:
        if update_data["category_id"] is not None:
            _verify_category(db, update_data["category_id"], form.user_id)

    for field, value in update_data.items():
        if field == "type":
            value = _parse_enum(value, FormType, "type")
        elif field == "status":
            value = _parse_enum(value, FormStatus, "status")
        elif field == "submission_limit":
            value = _parse_enum(value, SubmissionLimit, "submission_limit")
        elif field == "scoring_mode":
            value = _parse_enum(value, ScoringMode, "scoring_mode")
        elif field == "category_id":
            # None allowed to unset
            pass
        setattr(form, field, value)

    # Switching back to automatic allocation immediately restores the 100
    # point pool. Manual mode intentionally preserves creator-entered points.
    if (
        form.type == FormType.quiz
        and update_data.get("scoring_mode") == ScoringMode.auto
    ):
        distribute_quiz_points(form.id, db)

    if will_publish:
        _ensure_publishable(form, db)

    form.updated_at = _next_form_timestamp(form)
    db.commit()
    db.refresh(form)
    role = "owner" if form.user_id == user.id else "collaborator"
    return _form_dict(form, request, db, access_role=role)


def _prepare_quiz_after_form_conversion(form_id: int, db: Session) -> None:
    """form → quiz: mark the first option of each choice question as correct,
    reset all points, then auto-distribute quiz points across questions."""
    questions = (
        db.query(Question)
        .filter(Question.form_id == form_id, Question.is_deleted.is_(False))
        .order_by(Question.order_index)
        .all()
    )
    for q in questions:
        if q.type in (QuestionType.multiple_choice, QuestionType.checkbox):
            opts = sorted(q.options, key=lambda o: o.order_index or 0)
            if opts and not any(o.is_correct for o in opts):
                opts[0].is_correct = True
        q.points = 0
    distribute_quiz_points(form_id, db)


def _clear_correct_after_quiz_conversion(form_id: int, db: Session) -> None:
    """quiz → form: no correct answers are needed anymore + is_scored/answer_key/points dibersihkan (isolasi form never scored)."""
    db.query(QuestionOption).filter(
        QuestionOption.question_id.in_(
            db.query(Question.id).filter(Question.form_id == form_id, Question.is_deleted.is_(False))
        )
    ).update({"is_correct": False}, synchronize_session=False)
    db.query(Question).filter(Question.form_id == form_id, Question.is_deleted.is_(False)).update(
        {"is_scored": False, "points": 0, "answer_key": None}, synchronize_session=False
    )


# ── DELETE /forms/{form_id} ───────────────────────────────────────────────────

@router.delete("/forms/{form_id}")
def delete_form(form: Form = Depends(verify_form_owner), db: Session = Depends(get_db)):
    collab_user_ids = [
        row[0]
        for row in db.query(FormCollaborator.user_id).filter(FormCollaborator.form_id == form.id).all()
    ]
    fid = form.id
    _delete_form_files(form, db)
    db.delete(form)
    db.commit()
    for uid in collab_user_ids:
        hub.emit_form_removed_nowait(fid, uid)
    return {"message": "Form and all related data have been deleted"}


# ── PATCH /forms/{form_id}/publish ────────────────────────────────────────────

@router.patch("/forms/{form_id}/publish")
def publish_form(
    body: FormPublishRequest,
    form: Form = Depends(verify_form_access),
    db: Session = Depends(get_db),
):
    if body.status == "published":
        _ensure_publishable(form, db)

    form.status = _parse_enum(body.status, FormStatus, "status")
    form.updated_at = _next_form_timestamp(form)
    db.commit()
    return FormPublishResponse(
        message="Form published" if form.status == FormStatus.published else "Form moved to draft",
        short_code=form.short_code,
    )


def _copy_title(title: str | None) -> str:
    """Judul salinan + " (Copy)" tepat di kanan teks — disisip SEBELUM tag
    penutup terakhir (judul rich-text `<p>Judul</p>` → `<p>Judul (Copy)</p>`).
    Tempel di luar tag bikin "(Copy)" jatuh ke baris/blok baru."""
    suffix = " (Copy)"
    base = title or ""
    m = re.search(r"(</[a-zA-Z][^>]*>)\s*$", base)
    new = base[:m.start(1)] + suffix + base[m.start(1):] if m else base + suffix
    if len(new) > 1000:
        cut = 1000 - len(suffix)
        m2 = re.search(r"(</[a-zA-Z][^>]*>)\s*$", base[:cut])
        new = base[:m2.start(1)] + suffix + base[m2.start(1):cut] if m2 else base[:cut] + suffix
    return new


def _copy_stored_file(rel: str | None) -> str | None:
    """Salin file upload ke nama baru (uuid), kembalikan relative path baru.
    Bukan shared path — hapus salah satu tidak merenggut yang lain.
    File yatim / hilang dilewati (None) agar duplikasi tetap jalan."""
    if not rel:
        return None
    full = os.path.join(UPLOAD_DIR, rel.lstrip("/"))
    if not os.path.isfile(full):
        return None
    ext = os.path.splitext(rel)[1].lower()
    subdir = os.path.dirname(rel) or "question-images"
    new_rel = f"{subdir}/{uuid.uuid4().hex}{ext}"
    os.makedirs(os.path.join(UPLOAD_DIR, subdir), exist_ok=True)
    shutil.copy2(full, os.path.join(UPLOAD_DIR, new_rel.lstrip("/")))
    return new_rel


# ── POST /forms/{form_id}/duplicate ──────────────────────────────────────────

@router.post("/forms/{form_id}/duplicate", status_code=201)
def duplicate_form(
    request: Request,
    form: Form = Depends(verify_form_access),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Duplikat penuh 1 form: semua setting, sections, soal, opsi, dan media
    (banner + gambar soal/opsi disalin di disk). Submissions/jawaban TIDAK
    ikut. Judul + " (Copy)", status ikut form asli (fallback draft bila
    salinan tak layak publish, mis. jadwal sudah lewat)."""
    now = now_wib()
    new_title = _copy_title(form.title)

    copy = Form(
        user_id=user.id,
        title=new_title,
        description=form.description,
        type=form.type,
        display_style=form.display_style,
        status=form.status,
        require_login=form.require_login,
        theme_color=form.theme_color,
        banner_path=_copy_stored_file(form.banner_path),
        thank_you_message=form.thank_you_message,
        timer_seconds=form.timer_seconds,
        starts_at=form.starts_at,
        ends_at=form.ends_at,
        shuffle_questions=form.shuffle_questions,
        shuffle_options=form.shuffle_options,
        submission_limit=form.submission_limit,
        show_leaderboard=form.show_leaderboard,
        is_restricted=form.is_restricted,
        show_in_history=form.show_in_history,
        reveal_score=form.reveal_score,
        reveal_answers=form.reveal_answers,
        scoring_mode=form.scoring_mode,
        category_id=form.category_id if form.user_id == user.id else None,
        short_code=_generate_short_code(db),
        created_at=now,
        updated_at=now,
    )
    db.add(copy)
    db.flush()

    # Sections — petakan id lama → baru agar soal menempel ke section salinan.
    section_map: dict[int, int] = {}
    for s in (
        db.query(Section).filter(Section.form_id == form.id).order_by(Section.order_index).all()
    ):
        ns = Section(form_id=copy.id, title=s.title, order_index=s.order_index, created_at=now)
        db.add(ns)
        db.flush()
        section_map[s.id] = ns.id

    # group_id wacana di-remap agar grup salinan terisolasi dari aslinya.
    group_map: dict[str, str] = {}

    questions = (
        db.query(Question)
        .options(selectinload(Question.options).selectinload(QuestionOption.images), selectinload(Question.images))
        .filter(Question.form_id == form.id, Question.is_deleted.is_(False))
        .order_by(Question.order_index)
        .all()
    )
    for q in questions:
        gid = q.group_id
        if gid:
            gid = group_map.setdefault(gid, str(uuid.uuid4()))
        nq = Question(
            form_id=copy.id,
            section_id=section_map.get(q.section_id),
            type=q.type,
            question_text=q.question_text,
            points=q.points,
            is_scored=q.is_scored,
            is_required=q.is_required,
            group_id=gid,
            password_keyword=q.password_keyword,
            allow_other=q.allow_other,
            answer_key=q.answer_key,
            order_index=q.order_index,
            created_at=now,
        )
        db.add(nq)
        db.flush()
        opt_map: dict[int, QuestionOption] = {}
        for opt in sorted(q.options, key=lambda o: o.order_index or 0):
            nopt = QuestionOption(
                question_id=nq.id,
                option_text=opt.option_text,
                is_correct=opt.is_correct,
                order_index=opt.order_index,
            )
            db.add(nopt)
            db.flush()
            opt_map[opt.id] = nopt
        for img in sorted(q.images, key=lambda i: i.order_index or 0):
            p = _copy_stored_file(img.path)
            if p:
                db.add(Image(question_id=nq.id, path=p, order_index=img.order_index, created_at=now))
        for opt in sorted(q.options, key=lambda o: o.order_index or 0):
            for img in sorted(opt.images, key=lambda i: i.order_index or 0):
                p = _copy_stored_file(img.path)
                if p:
                    db.add(Image(option_id=opt_map[opt.id].id, path=p, order_index=img.order_index, created_at=now))

    if copy.status == FormStatus.published:
        try:
            _ensure_publishable(copy, db)
        except HTTPException:
            copy.status = FormStatus.draft
    db.commit()
    db.refresh(copy)
    return _form_dict(copy, request, db)


# ── PATCH /forms/{form_id}/questions/points ─────────────────────────────────

@router.patch("/forms/{form_id}/questions/points")
def batch_update_points(
    body: BatchPointsUpdate,
    form: Form = Depends(verify_form_access),
    db: Session = Depends(get_db),
):
    if form.type != FormType.quiz:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Fitur ini hanya tersedia untuk tipe quiz",
        )
    if form.scoring_mode == ScoringMode.auto:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Ubah poin per soal secara manual hanya bisa di mode Manual",
        )

    from sqlalchemy import or_
    from app.models.question import QuestionType
    _NO_GRADE = (QuestionType.date, QuestionType.time, QuestionType.datetime, QuestionType.file_upload, QuestionType.dropdown)
    updated = (
        db.query(Question)
        .filter(
            Question.form_id == form.id,
            Question.is_scored.is_(True),
            Question.is_deleted.is_(False),
            Question.type.notin_(_NO_GRADE),
            or_(
                Question.type != QuestionType.essay,
                Question.answer_key.isnot(None),
            ),
        )
        .update({"points": body.points}, synchronize_session=False)
    )
    db.commit()
    return {"message": f"Semua soal dinilai diatur ke {body.points} poin", "updated_count": updated}
