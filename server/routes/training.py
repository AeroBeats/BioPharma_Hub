"""Org-scoped GLP training & qualification records.

Lifecycle: assigned (SD/org_admin creates for a member) -> signed (the trainee
personally acknowledges with password e-signature; nobody can sign for them)
-> voided (reason + e-signature). QA has read + audit access only (GLP
separation of duties). A signed record is the qualification evidence that the
trainee may perform work covered by the referenced SOP/protocol.
"""
from __future__ import annotations

import datetime as dt

from flask import Blueprint, g, jsonify, request
from sqlalchemy import func, select

from audit import write_audit, verify_and_sign
from models import (
    AuditLog, Membership, Organization, Signature, StudyProtocol, TrainingRecord,
    User, utcnow,
    TRAINING_ASSIGNED, TRAINING_SIGNED, TRAINING_VOIDED, TRAINING_MANAGE_ROLES,
    TRAINING_MATERIAL_TYPES,
    ROLE_ORG_ADMIN, ROLE_QA, ROLE_SD,
)
from security import login_required, org_role, can_use_org_data

bp = Blueprint("training", __name__, url_prefix="/api/orgs/<int:org_id>/training")

_MAXLEN = {"topic": 200, "trainer_name": 100, "material_type": 40}
_CONTENT_MAXLEN = 20000


def _active_org(db, org_id: int) -> Organization | None:
    org = db.get(Organization, org_id)
    return None if (org is None or org.is_deleted) else org


def _read_guard(db, org_id: int):
    org = _active_org(db, org_id)
    if org is None:
        return None, (jsonify(ok=False, error="组织不存在"), 404)
    if org_role(db, g.user, org_id) is None:
        return None, (jsonify(ok=False, error="forbidden"), 403)
    return org, None


def _manage_guard(db, org_id: int):
    org = _active_org(db, org_id)
    if org is None:
        return None, (jsonify(ok=False, error="组织不存在"), 404)
    if not can_use_org_data(db, g.user, org_id):
        return None, (jsonify(ok=False, error="forbidden"), 403)
    if org_role(db, g.user, org_id) not in TRAINING_MANAGE_ROLES:
        return None, (jsonify(ok=False, error="仅 SD / 组织管理员可管理培训记录"), 403)
    return org, None


def _can_audit(db, org_id: int) -> bool:
    return org_role(db, g.user, org_id) in (ROLE_ORG_ADMIN, ROLE_QA, ROLE_SD)


def _parse_dt(v) -> dt.datetime | None:
    if not v:
        return None
    s = str(v).strip()
    if not s:
        return None
    try:
        d = dt.date.fromisoformat(s[:10])
    except ValueError:
        return None
    return dt.datetime(d.year, d.month, d.day, tzinfo=dt.timezone.utc)


def _clean_fields(data: dict) -> dict:
    out = {}
    for f in TrainingRecord.FIELDS:
        if f in data:
            v = data[f]
            s = "" if v is None else str(v)
            limit = _MAXLEN.get(f, _CONTENT_MAXLEN)
            out[f] = s.strip()[:limit] if f in _MAXLEN else s[:limit]
    return out


def _next_training_no(db, org: Organization) -> str:
    year = utcnow().year
    prefix = f"TR-{org.org_code}-{year}-"
    count = db.execute(
        select(func.count()).select_from(TrainingRecord).where(
            TrainingRecord.org_id == org.id,
            TrainingRecord.training_no.like(prefix + "%"),
        )
    ).scalar() or 0
    return f"{prefix}{count + 1:04d}"


def _get_record(db, org_id: int, rec_id: int) -> TrainingRecord | None:
    r = db.get(TrainingRecord, rec_id)
    if r is None or r.is_deleted or r.org_id != org_id:
        return None
    return r


def _user_name(db, user_id) -> str:
    if not user_id:
        return ""
    u = db.get(User, user_id)
    return (u.display_name or u.username) if u else ""


def _signatures(db, rec_id: int):
    rows = db.execute(
        select(Signature).where(
            Signature.record_type == "training_record",
            Signature.record_id == str(rec_id),
        ).order_by(Signature.signed_at.asc(), Signature.id.asc())
    ).scalars().all()
    return [s.to_dict() for s in rows]


def _active_member_ids(db, org_id: int) -> set:
    rows = db.execute(
        select(Membership.user_id).where(
            Membership.org_id == org_id, Membership.deleted_at.is_(None))
    ).scalars().all()
    return set(rows)


def _resolve_protocol(db, org_id: int, protocol_id) -> StudyProtocol | None:
    if not protocol_id:
        return None
    p = db.get(StudyProtocol, protocol_id)
    if p is None or p.is_deleted or p.org_id != org_id:
        return None
    return p


@bp.get("")
@login_required
def list_training(org_id: int):
    db = g.db
    _, err = _read_guard(db, org_id)
    if err:
        return err
    rows = db.execute(
        select(TrainingRecord).where(TrainingRecord.org_id == org_id,
                                     TrainingRecord.deleted_at.is_(None))
        .order_by(TrainingRecord.created_at.desc(), TrainingRecord.id.desc())
    ).scalars().all()
    items = []
    for r in rows:
        d = r.to_dict()
        d["traineeName"] = _user_name(db, r.trainee_id)
        d["createdByName"] = _user_name(db, r.created_by)
        d["canSign"] = (r.status == TRAINING_ASSIGNED and r.trainee_id == g.user.id)
        items.append(d)
    can_manage = org_role(db, g.user, org_id) in TRAINING_MANAGE_ROLES
    members, protocols = [], []
    if can_manage:
        mrows = db.execute(
            select(Membership, User).join(User, User.id == Membership.user_id)
            .where(Membership.org_id == org_id, Membership.deleted_at.is_(None))
        ).all()
        members = [{"userId": m.user_id, "name": (u.display_name or u.username),
                    "role": m.role} for m, u in mrows]
        prows = db.execute(
            select(StudyProtocol).where(StudyProtocol.org_id == org_id,
                                        StudyProtocol.deleted_at.is_(None))
            .order_by(StudyProtocol.protocol_no.asc())
        ).scalars().all()
        protocols = [{"id": p.id, "protocolNo": p.protocol_no, "title": p.title,
                      "status": p.status} for p in prows]
    return jsonify(
        ok=True, items=items, members=members, protocols=protocols,
        canManage=can_manage, canAudit=_can_audit(db, org_id),
        materialTypes=list(TRAINING_MATERIAL_TYPES),
    )


@bp.post("")
@login_required
def create_training(org_id: int):
    db = g.db
    org, err = _manage_guard(db, org_id)
    if err:
        return err
    data = request.get_json(silent=True) or {}
    fields = _clean_fields(data)
    if not fields.get("topic"):
        return jsonify(ok=False, error="培训主题不能为空"), 400
    trainee_id = data.get("traineeId")
    try:
        trainee_id = int(trainee_id)
    except (TypeError, ValueError):
        return jsonify(ok=False, error="请选择受训人"), 400
    if trainee_id not in _active_member_ids(db, org_id):
        return jsonify(ok=False, error="受训人必须是本组织在册成员"), 400
    material_type = fields.get("material_type", "其他")
    if material_type not in TRAINING_MATERIAL_TYPES:
        return jsonify(ok=False, error="无效的培训类别"), 400
    protocol = _resolve_protocol(db, org_id, data.get("protocolId"))
    if data.get("protocolId") and protocol is None:
        return jsonify(ok=False, error="关联方案不存在"), 400
    rec = TrainingRecord(
        org_id=org_id, training_no=_next_training_no(db, org),
        trainee_id=trainee_id, created_by=g.user.id, version=1,
        protocol_id=protocol.id if protocol else None,
        training_date=_parse_dt(data.get("trainingDate")),
        due_date=_parse_dt(data.get("dueDate")),
        **fields,
    )
    db.add(rec)
    db.flush()
    write_audit(db, actor=g.user, action="training.create", entity_type="training_record",
                entity_id=rec.id, org_id=org_id, after=rec.to_dict(),
                reason=f"指派培训：{rec.topic}（受训人 {_user_name(db, trainee_id)}）")
    db.commit()
    return jsonify(ok=True, record=rec.to_dict()), 201


@bp.get("/<int:rec_id>")
@login_required
def get_training(org_id: int, rec_id: int):
    db = g.db
    _, err = _read_guard(db, org_id)
    if err:
        return err
    rec = _get_record(db, org_id, rec_id)
    if rec is None:
        return jsonify(ok=False, error="培训记录不存在"), 404
    d = rec.to_dict()
    d["traineeName"] = _user_name(db, rec.trainee_id)
    d["createdByName"] = _user_name(db, rec.created_by)
    if rec.protocol_id:
        p = db.get(StudyProtocol, rec.protocol_id)
        d["protocolNo"] = p.protocol_no if p else ""
    return jsonify(
        ok=True, record=d, signatures=_signatures(db, rec_id),
        canManage=org_role(db, g.user, org_id) in TRAINING_MANAGE_ROLES,
        canSign=rec.status == TRAINING_ASSIGNED and rec.trainee_id == g.user.id,
        canAudit=_can_audit(db, org_id),
    )


@bp.patch("/<int:rec_id>")
@login_required
def update_training(org_id: int, rec_id: int):
    db = g.db
    _, err = _manage_guard(db, org_id)
    if err:
        return err
    rec = _get_record(db, org_id, rec_id)
    if rec is None:
        return jsonify(ok=False, error="培训记录不存在"), 404
    if rec.status != TRAINING_ASSIGNED:
        return jsonify(ok=False, error="已签收/已作废的培训记录不可修改"), 409
    data = request.get_json(silent=True) or {}
    fields = _clean_fields(data)
    if "topic" in fields and not fields["topic"]:
        return jsonify(ok=False, error="培训主题不能为空"), 400
    if "material_type" in fields and fields["material_type"] not in TRAINING_MATERIAL_TYPES:
        return jsonify(ok=False, error="无效的培训类别"), 400
    if "protocolId" in data:
        protocol = _resolve_protocol(db, org_id, data.get("protocolId"))
        if data.get("protocolId") and protocol is None:
            return jsonify(ok=False, error="关联方案不存在"), 400
        fields["protocol_id"] = protocol.id if protocol else None
    if "trainingDate" in data:
        fields["training_date"] = _parse_dt(data.get("trainingDate"))
    if "dueDate" in data:
        fields["due_date"] = _parse_dt(data.get("dueDate"))
    if not fields:
        return jsonify(ok=False, error="没有要更新的字段"), 400
    before = rec.to_dict()
    for k, v in fields.items():
        setattr(rec, k, v)
    rec.version = (rec.version or 1) + 1
    write_audit(db, actor=g.user, action="training.update", entity_type="training_record",
                entity_id=rec.id, org_id=org_id, before=before, after=rec.to_dict())
    db.commit()
    return jsonify(ok=True, record=rec.to_dict())


@bp.post("/<int:rec_id>/sign")
@login_required
def sign_training(org_id: int, rec_id: int):
    db = g.db
    _, err = _read_guard(db, org_id)
    if err:
        return err
    rec = _get_record(db, org_id, rec_id)
    if rec is None:
        return jsonify(ok=False, error="培训记录不存在"), 404
    if rec.trainee_id != g.user.id:
        return jsonify(ok=False, error="只能由受训人本人签收"), 403
    if rec.status != TRAINING_ASSIGNED:
        return jsonify(ok=False, error="当前状态不可签收"), 409
    data = request.get_json(silent=True) or {}
    if not verify_and_sign(db, user=g.user, password=str(data.get("password", "")),
                           record_type="training_record", record_id=rec.id,
                           meaning="培训签收"):
        return jsonify(ok=False, error="密码不正确，签收取消"), 400
    before = rec.to_dict()
    rec.status = TRAINING_SIGNED
    rec.signed_at = utcnow()
    rec.training_date = rec.training_date or utcnow()
    rec.version = (rec.version or 1) + 1
    write_audit(db, actor=g.user, action="training.sign", entity_type="training_record",
                entity_id=rec.id, org_id=org_id, before=before, after=rec.to_dict())
    db.commit()
    return jsonify(ok=True, record=rec.to_dict(), signatures=_signatures(db, rec.id))


@bp.post("/<int:rec_id>/void")
@login_required
def void_training(org_id: int, rec_id: int):
    db = g.db
    _, err = _manage_guard(db, org_id)
    if err:
        return err
    rec = _get_record(db, org_id, rec_id)
    if rec is None:
        return jsonify(ok=False, error="培训记录不存在"), 404
    if rec.status == TRAINING_VOIDED:
        return jsonify(ok=False, error="记录已作废"), 409
    data = request.get_json(silent=True) or {}
    reason = str(data.get("reason", "")).strip()[:2000]
    if not reason:
        return jsonify(ok=False, error="作废必须填写原因"), 400
    before = rec.to_dict()
    if not verify_and_sign(db, user=g.user, password=str(data.get("password", "")),
                           record_type="training_record", record_id=rec.id,
                           meaning="培训记录作废"):
        return jsonify(ok=False, error="密码不正确，作废取消"), 400
    rec.status = TRAINING_VOIDED
    rec.void_reason = reason
    rec.version = (rec.version or 1) + 1
    write_audit(db, actor=g.user, action="training.void", entity_type="training_record",
                entity_id=rec.id, org_id=org_id, before=before,
                after=rec.to_dict(), reason=reason)
    db.commit()
    return jsonify(ok=True, record=rec.to_dict())


@bp.get("/<int:rec_id>/audit")
@login_required
def training_audit(org_id: int, rec_id: int):
    db = g.db
    org = _active_org(db, org_id)
    if org is None:
        return jsonify(ok=False, error="组织不存在"), 404
    if not _can_audit(db, org_id):
        return jsonify(ok=False, error="forbidden"), 403
    rec = _get_record(db, org_id, rec_id)
    if rec is None:
        return jsonify(ok=False, error="培训记录不存在"), 404
    rows = db.execute(
        select(AuditLog).where(
            AuditLog.entity_type == "training_record",
            AuditLog.entity_id == str(rec_id),
        ).order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
    ).scalars().all()
    return jsonify(ok=True, entries=[r.to_dict() for r in rows],
                   signatures=_signatures(db, rec_id))
