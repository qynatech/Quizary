from sqlalchemy import Column, BigInteger, ForeignKey, DateTime, UniqueConstraint, Index
from sqlalchemy.orm import relationship

from app.database import Base


class FormCollaborator(Base):
    __tablename__ = "form_collaborators"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    form_id = Column(BigInteger, ForeignKey("forms.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=True)

    form = relationship("Form")
    user = relationship("User")

    __table_args__ = (
        UniqueConstraint("form_id", "user_id", name="uq_form_collaborators_form_user"),
        Index("idx_form_collaborators_user", "user_id"),
    )
