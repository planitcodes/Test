from sqlalchemy.orm import Session

from .logs import redact_obj
from .models import AuditLog


def audit(db: Session, action: str, target: str = "", actor: str = "system", ip: str = "", **detail) -> None:
    db.add(AuditLog(actor=actor, action=action, target=target[:300], detail=redact_obj(detail), ip=ip))
