"""Org-scoped GLP study entity + full-chain traceability.

A study ties the approved protocol, its study director and — via append-only
StudyLinks — every reagent lot, instrument, operator and report used. Each
link freezes a human-readable snapshot (lot no / protocol version / equipment
no / person name / report no) at link time, so the chain
study → protocol version → lot → instrument → operator → raw data
stays truthful even if the source records change later.
"""
from __future__ import annotations

from flask import Blueprint, g, jsonify, request
from sqlalchemy import func, select

from audit import write_audit
from models import (
    AuditLog, Equipment, InventoryItem, Membership, Organization, ReportAttachment,
    Study, StudyLink, StudyProtocol, StudyReport, TrainingRecord, User, utcnow,
    STUDY_PLANNED, STUDY_ONGOING, STUDY_COMPLETED, STUDY_STATUSES,
    STUDY_MANAGE_ROLES, STUDY_LINK_TYPES, TRAINING_SIGNED,
    ROLE_ORG_ADMIN, ROLE_QA, ROLE_SD,
)
from security import login_required, org_role, can_use_org_data

bp = Blueprint("studies", __name__, url_prefix="/api/orgs/<int:org_id>/studies")

_MAXLEN = {"title": 200, "start_date": 32, "end_date": 32}
_SUMMARY_MAXLEN = 20000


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
    if org_role(db, g.user, org_id) not in STUDY_MANAGE_ROLES:
        return None, (jsonify(ok=False, error="仅 SD / 组织管理员可管理研究"), 403)
    return org, None


def _can_audit(db, org_id: int) -> bool:
    return org_role(db, g.user, org_id) in (ROLE_ORG_ADMIN, ROLE_QA, ROLE_SD)


def _user_name(db, user_id) -> str:
    if not user_id:
        return ""
    u = db.get(User, user_id)
    return (u.display_name or u.username) if u else ""


def _next_study_no(db, org: Organization) -> str:
    year = utcnow().year
    prefix = f"ST-{org.org_code}-{year}-"
    count = db.execute(
        select(func.count()).select_from(Study).where(
            Study.org_id == org.id, Study.study_no.like(prefix + "%"),
        )
    ).scalar() or 0
    return f"{prefix}{count + 1:04d}"


def _get_study(db, org_id: int, study_id: int) -> Study | None:
    s = db.get(Study, study_id)
    if s is None or s.is_deleted or s.org_id != org_id:
        return None
    return s


def _links(db, study_id: int):
    rows = db.execute(
        select(StudyLink).where(StudyLink.study_id == study_id,
                                StudyLink.deleted_at.is_(None))
        .order_by(StudyLink.created_at.asc(), StudyLink.id.asc())
    ).scalars().all()
    out = []
    for r in rows:
        d = r.to_dict()
        d["createdByName"] = _user_name(db, r.created_by)
        out.append(d)
    return out


def _decorate(db, s: Study) -> dict:
    d = s.to_dict()
    d["createdByName"] = _user_name(db, s.created_by)
    d["sdName"] = _user_name(db, s.sd_id)
    if s.protocol_id:
        p = db.get(StudyProtocol, s.protocol_id)
        d["protocolNo"] = p.protocol_no if p else ""
        d["protocolStatus"] = p.status if p else ""
    else:
        d["protocolNo"] = ""
        d["protocolStatus"] = ""
    return d


def _resolve_snapshot(db, org_id: int, link_type: str, ref_id: int) -> str | None:
    if link_type == "protocol":
        p = db.get(StudyProtocol, ref_id)
        if p is None or p.is_deleted or p.org_id != org_id:
            return None
        return f"{p.protocol_no} v{p.version}（{p.status}）{p.title}"
    if link_type == "reagent":
        it = db.get(InventoryItem, ref_id)
        if it is None or it.is_deleted or it.org_id != org_id:
            return None
        return f"{it.name}｜批号 {it.batch or '无'}｜效期 {it.expiry or '无'}"
    if link_type == "equipment":
        e = db.get(Equipment, ref_id)
        if e is None or e.is_deleted or e.org_id != org_id:
            return None
        return f"{e.equip_no} {e.name}（{e.status}）"
    if link_type == "operator":
        m = db.execute(
            select(Membership).where(Membership.org_id == org_id,
                                     Membership.user_id == ref_id,
                                     Membership.deleted_at.is_(None))
        ).scalars().first()
        if m is None:
            return None
        return f"{_user_name(db, ref_id)}（{m.role}）"
    if link_type == "report":
        r = db.get(StudyReport, ref_id)
        if r is None or r.is_deleted or r.org_id != org_id:
            return None
        return f"{r.report_no}（{r.status}）{r.title}"
    return None


@bp.get("")
@login_required
def list_studies(org_id: int):
    db = g.db
    _, err = _read_guard(db, org_id)
    if err:
        return err
    rows = db.execute(
        select(Study).where(Study.org_id == org_id, Study.deleted_at.is_(None))
        .order_by(Study.created_at.desc(), Study.id.desc())
    ).scalars().all()
    return jsonify(
        ok=True, items=[_decorate(db, s) for s in rows],
        canManage=org_role(db, g.user, org_id) in STUDY_MANAGE_ROLES,
        canRecord=can_use_org_data(db, g.user, org_id),
        canAudit=_can_audit(db, org_id),
        statuses=list(STUDY_STATUSES), linkTypes=list(STUDY_LINK_TYPES),
    )


@bp.post("")
@login_required
def create_study(org_id: int):
    db = g.db
    org, err = _manage_guard(db, org_id)
    if err:
        return err
    data = request.get_json(silent=True) or {}
    title = str(data.get("title", "")).strip()[:200]
    if not title:
        return jsonify(ok=False, error="研究标题不能为空"), 400
    protocol_id = data.get("protocolId")
    if protocol_id:
        p = db.get(StudyProtocol, int(protocol_id))
        if p is None or p.is_deleted or p.org_id != org_id:
            return jsonify(ok=False, error="关联方案不存在"), 400
        protocol_id = p.id
    else:
        protocol_id = None
    sd_id = data.get("sdId")
    if sd_id:
        sd_id = int(sd_id)
        m = db.execute(
            select(Membership).where(Membership.org_id == org_id,
                                     Membership.user_id == sd_id,
                                     Membership.deleted_at.is_(None))
        ).scalars().first()
        if m is None:
            return jsonify(ok=False, error="研究负责人必须是本组织在册成员"), 400
    else:
        sd_id = None
    study = Study(
        org_id=org_id, study_no=_next_study_no(db, org), title=title,
        protocol_id=protocol_id, sd_id=sd_id, created_by=g.user.id, version=1,
        start_date=str(data.get("startDate", "")).strip()[:32],
        end_date=str(data.get("endDate", "")).strip()[:32],
        summary=str(data.get("summary", ""))[:_SUMMARY_MAXLEN],
    )
    db.add(study)
    db.flush()
    write_audit(db, actor=g.user, action="study.create", entity_type="study",
                entity_id=study.id, org_id=org_id, after=study.to_dict())
    if protocol_id:
        snap = _resolve_snapshot(db, org_id, "protocol", protocol_id)
        link = StudyLink(org_id=org_id, study_id=study.id, link_type="protocol",
                         ref_id=protocol_id, snapshot=snap or "", created_by=g.user.id)
        db.add(link)
        db.flush()
        write_audit(db, actor=g.user, action="study.link", entity_type="study",
                    entity_id=study.id, org_id=org_id, after=link.to_dict(),
                    reason="创建研究时自动关联方案")
    db.commit()
    return jsonify(ok=True, study=study.to_dict()), 201


@bp.get("/<int:study_id>")
@login_required
def get_study(org_id: int, study_id: int):
    db = g.db
    _, err = _read_guard(db, org_id)
    if err:
        return err
    study = _get_study(db, org_id, study_id)
    if study is None:
        return jsonify(ok=False, error="研究不存在"), 404
    return jsonify(
        ok=True, study=_decorate(db, study), links=_links(db, study_id),
        canManage=org_role(db, g.user, org_id) in STUDY_MANAGE_ROLES,
        canRecord=can_use_org_data(db, g.user, org_id),
        canAudit=_can_audit(db, org_id),
    )


@bp.patch("/<int:study_id>")
@login_required
def update_study(org_id: int, study_id: int):
    db = g.db
    _, err = _manage_guard(db, org_id)
    if err:
        return err
    study = _get_study(db, org_id, study_id)
    if study is None:
        return jsonify(ok=False, error="研究不存在"), 404
    if study.archived_at:
        return jsonify(ok=False, error="已归档研究为只读，如需修改请先解除归档"), 409
    data = request.get_json(silent=True) or {}
    before = study.to_dict()
    if "title" in data:
        title = str(data.get("title", "")).strip()[:200]
        if not title:
            return jsonify(ok=False, error="研究标题不能为空"), 400
        study.title = title
    if "status" in data and str(data["status"]) in STUDY_STATUSES:
        study.status = str(data["status"])
    for f in ("start_date", "end_date"):
        key = "startDate" if f == "start_date" else "endDate"
        if key in data:
            setattr(study, f, str(data.get(key, "")).strip()[:32])
    if "summary" in data:
        study.summary = str(data.get("summary", ""))[:_SUMMARY_MAXLEN]
    study.version = (study.version or 1) + 1
    write_audit(db, actor=g.user, action="study.update", entity_type="study",
                entity_id=study.id, org_id=org_id, before=before, after=study.to_dict())
    db.commit()
    return jsonify(ok=True, study=study.to_dict())


@bp.post("/<int:study_id>/links")
@login_required
def add_link(org_id: int, study_id: int):
    db = g.db
    _, err = _read_guard(db, org_id)
    if err:
        return err
    if not can_use_org_data(db, g.user, org_id):
        return jsonify(ok=False, error="forbidden"), 403
    study = _get_study(db, org_id, study_id)
    if study is None:
        return jsonify(ok=False, error="研究不存在"), 404
    if study.archived_at:
        return jsonify(ok=False, error="已归档研究为只读，如需修改请先解除归档"), 409
    data = request.get_json(silent=True) or {}
    link_type = str(data.get("linkType", "")).strip()
    if link_type not in STUDY_LINK_TYPES:
        return jsonify(ok=False, error="无效的关联类型"), 400
    try:
        ref_id = int(data.get("refId"))
    except (TypeError, ValueError):
        return jsonify(ok=False, error="请选择要关联的记录"), 400
    snapshot = _resolve_snapshot(db, org_id, link_type, ref_id)
    if snapshot is None:
        return jsonify(ok=False, error="被关联的记录不存在或不属于本组织"), 400
    link = StudyLink(org_id=org_id, study_id=study_id, link_type=link_type,
                     ref_id=ref_id, snapshot=snapshot,
                     note=str(data.get("note", "")).strip()[:500],
                     created_by=g.user.id)
    db.add(link)
    db.flush()
    write_audit(db, actor=g.user, action="study.link", entity_type="study",
                entity_id=study_id, org_id=org_id, after=link.to_dict(),
                reason=f"追溯链：{link_type} → {snapshot}")
    db.commit()
    return jsonify(ok=True, link=link.to_dict()), 201


@bp.get("/<int:study_id>/trace")
@login_required
def trace_study(org_id: int, study_id: int):
    db = g.db
    _, err = _read_guard(db, org_id)
    if err:
        return err
    study = _get_study(db, org_id, study_id)
    if study is None:
        return jsonify(ok=False, error="研究不存在"), 404
    links = _links(db, study_id)
    operators = []
    for l in links:
        if l["linkType"] != "operator":
            continue
        signed = db.execute(
            select(TrainingRecord).where(
                TrainingRecord.org_id == org_id,
                TrainingRecord.trainee_id == l["refId"],
                TrainingRecord.status == TRAINING_SIGNED,
                TrainingRecord.deleted_at.is_(None),
                *(() if study.protocol_id is None else (TrainingRecord.protocol_id == study.protocol_id,)),
            )
        ).scalars().first()
        operators.append({
            "userId": l["refId"], "snapshot": l["snapshot"],
            "qualifiedForProtocol": signed is not None,
            "trainingNo": signed.training_no if signed else "",
        })
    reports = []
    for l in links:
        if l["linkType"] != "report":
            continue
        atts = db.execute(
            select(ReportAttachment).where(
                ReportAttachment.report_id == l["refId"],
                ReportAttachment.deleted_at.is_(None),
                ReportAttachment.superseded.is_(False),
            )
        ).scalars().all()
        reports.append({
            "reportId": l["refId"], "snapshot": l["snapshot"],
            "attachments": [{"name": a.original_name, "sha256": a.sha256} for a in atts],
        })
    return jsonify(ok=True, study=_decorate(db, study), links=links,
                   operators=operators, reports=reports)


@bp.get("/<int:study_id>/audit")
@login_required
def study_audit(org_id: int, study_id: int):
    db = g.db
    org = _active_org(db, org_id)
    if org is None:
        return jsonify(ok=False, error="组织不存在"), 404
    if not _can_audit(db, org_id):
        return jsonify(ok=False, error="forbidden"), 403
    study = _get_study(db, org_id, study_id)
    if study is None:
        return jsonify(ok=False, error="研究不存在"), 404
    rows = db.execute(
        select(AuditLog).where(
            AuditLog.entity_type == "study",
            AuditLog.entity_id == str(study_id),
        ).order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
    ).scalars().all()
    return jsonify(ok=True, entries=[r.to_dict() for r in rows])
