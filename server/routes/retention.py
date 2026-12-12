"""Org-scoped record retention & archiving (GLP 记录保留与归档).

Retention policies declare how long each record type must be kept. Studies —
the final GLP records — can be archived (reason + e-signature): archived
studies stay readable by all org members (受控访问) but reject any edit or
new traceability link, preserving the chain exactly as closed. Unarchiving
is equally signed and audited. Archive audits attach to the study's own
timeline so the full life-cycle reads in one place.
"""
from __future__ import annotations

from flask import Blueprint, g, jsonify, request
from sqlalchemy import select

from audit import write_audit, verify_and_sign
from models import (
    Organization, RetentionPolicy, Study, User, utcnow,
    RETENTION_RECORD_TYPES, RETENTION_MANAGE_ROLES, STUDY_COMPLETED,
)
from security import login_required, org_role

bp = Blueprint("retention", __name__, url_prefix="/api/orgs/<int:org_id>/retention")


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
    if org_role(db, g.user, org_id) not in RETENTION_MANAGE_ROLES:
        return None, (jsonify(ok=False, error="仅 SD / 组织管理员可管理保留策略"), 403)
    return org, None


def _user_name(db, user_id) -> str:
    if not user_id:
        return ""
    u = db.get(User, user_id)
    return (u.display_name or u.username) if u else ""


def _get_study(db, org_id: int, study_id: int) -> Study | None:
    s = db.get(Study, study_id)
    if s is None or s.is_deleted or s.org_id != org_id:
        return None
    return s


def _policy_dict(db, p: RetentionPolicy) -> dict:
    d = p.to_dict()
    d["createdByName"] = _user_name(db, p.created_by)
    return d


@bp.get("")
@login_required
def list_retention(org_id: int):
    db = g.db
    _, err = _read_guard(db, org_id)
    if err:
        return err
    policies = db.execute(
        select(RetentionPolicy).where(RetentionPolicy.org_id == org_id,
                                      RetentionPolicy.deleted_at.is_(None))
        .order_by(RetentionPolicy.id.asc())
    ).scalars().all()
    studies = db.execute(
        select(Study).where(Study.org_id == org_id, Study.deleted_at.is_(None))
        .order_by(Study.created_at.desc(), Study.id.desc())
    ).scalars().all()
    study_policy = next((p for p in policies if p.record_type == "study"), None)
    items = []
    for s in studies:
        items.append({
            "id": s.id, "studyNo": s.study_no, "title": s.title,
            "status": s.status, "endDate": s.end_date,
            "archived": bool(s.archived_at),
            "archivedAt": s.archived_at.isoformat() if s.archived_at else None,
            "archiveReason": s.archive_reason,
            # 已完成且未归档 → 到达保留期后可归档的候选
            "archiveDue": bool(study_policy) and s.status == STUDY_COMPLETED and not s.archived_at,
        })
    return jsonify(ok=True, policies=[_policy_dict(db, p) for p in policies],
                   studies=items, recordTypes=list(RETENTION_RECORD_TYPES),
                   retentionYears=study_policy.retention_years if study_policy else None,
                   canManage=org_role(db, g.user, org_id) in RETENTION_MANAGE_ROLES)


@bp.post("/policies")
@login_required
def create_policy(org_id: int):
    db = g.db
    _, err = _manage_guard(db, org_id)
    if err:
        return err
    data = request.get_json(silent=True) or {}
    record_type = str(data.get("recordType", "")).strip()
    if record_type not in RETENTION_RECORD_TYPES:
        return jsonify(ok=False, error="无效的记录类型"), 400
    existing = db.execute(
        select(RetentionPolicy).where(RetentionPolicy.org_id == org_id,
                                      RetentionPolicy.record_type == record_type,
                                      RetentionPolicy.deleted_at.is_(None))
    ).scalars().first()
    if existing is not None:
        return jsonify(ok=False, error="该记录类型已有保留策略，请直接修改"), 409
    try:
        years = max(1, min(100, int(data.get("retentionYears", 10))))
    except (TypeError, ValueError):
        years = 10
    policy = RetentionPolicy(
        org_id=org_id, record_type=record_type, retention_years=years,
        note=str(data.get("note", ""))[:2000], created_by=g.user.id, version=1,
    )
    db.add(policy)
    db.flush()
    write_audit(db, actor=g.user, action="retention.policy.create",
                entity_type="retention_policy", entity_id=policy.id,
                org_id=org_id, after=policy.to_dict())
    db.commit()
    return jsonify(ok=True, policy=policy.to_dict()), 201


@bp.patch("/policies/<int:policy_id>")
@login_required
def update_policy(org_id: int, policy_id: int):
    db = g.db
    _, err = _manage_guard(db, org_id)
    if err:
        return err
    policy = db.get(RetentionPolicy, policy_id)
    if policy is None or policy.is_deleted or policy.org_id != org_id:
        return jsonify(ok=False, error="策略不存在"), 404
    data = request.get_json(silent=True) or {}
    before = policy.to_dict()
    if "retentionYears" in data:
        try:
            policy.retention_years = max(1, min(100, int(data.get("retentionYears"))))
        except (TypeError, ValueError):
            return jsonify(ok=False, error="无效的保留年限"), 400
    if "note" in data:
        policy.note = str(data.get("note", ""))[:2000]
    policy.version = (policy.version or 1) + 1
    write_audit(db, actor=g.user, action="retention.policy.update",
                entity_type="retention_policy", entity_id=policy.id,
                org_id=org_id, before=before, after=policy.to_dict())
    db.commit()
    return jsonify(ok=True, policy=policy.to_dict())


def _archive(org_id: int, study_id: int, unarchive: bool):
    db = g.db
    _, err = _manage_guard(db, org_id)
    if err:
        return err
    study = _get_study(db, org_id, study_id)
    if study is None:
        return jsonify(ok=False, error="研究不存在"), 404
    if unarchive:
        if not study.archived_at:
            return jsonify(ok=False, error="研究未归档"), 409
    else:
        if study.archived_at:
            return jsonify(ok=False, error="研究已归档"), 409
        if study.status != STUDY_COMPLETED:
            return jsonify(ok=False, error="仅已完成的研究可归档"), 400
    data = request.get_json(silent=True) or {}
    reason = str(data.get("reason", "")).strip()[:2000]
    if not reason:
        return jsonify(ok=False, error="必须填写原因"), 400
    meaning = "研究归档解除" if unarchive else "研究记录归档"
    if not verify_and_sign(db, user=g.user, password=str(data.get("password", "")),
                           record_type="study", record_id=study.id, meaning=meaning):
        return jsonify(ok=False, error="密码不正确，操作取消"), 400
    before = study.to_dict()
    if unarchive:
        study.archived_at = None
        study.archive_reason = ""
        action = "study.unarchive"
    else:
        study.archived_at = utcnow()
        study.archive_reason = reason
        action = "study.archive"
    study.version = (study.version or 1) + 1
    # 归档审计挂在 study 实体上，与研究自身的审计时间线合流
    write_audit(db, actor=g.user, action=action, entity_type="study",
                entity_id=study.id, org_id=org_id, before=before,
                after=study.to_dict(), reason=reason)
    db.commit()
    return jsonify(ok=True, study=study.to_dict())


@bp.post("/studies/<int:study_id>/archive")
@login_required
def archive_study(org_id: int, study_id: int):
    return _archive(org_id, study_id, unarchive=False)


@bp.post("/studies/<int:study_id>/unarchive")
@login_required
def unarchive_study(org_id: int, study_id: int):
    return _archive(org_id, study_id, unarchive=True)
