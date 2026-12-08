"""Org-scoped GLP study protocol routes with supervisor review.

Lifecycle: draft -> submitted -> approved (locked, e-signed) / rejected
(author edits and resubmits) -> voided (reason + e-signature).
Supervisors (org_admin / sd) review submissions but NEVER their own protocol
(GLP segregation of duties). An approved protocol can seed a draft StudyReport:
the shared method sections are copied verbatim so the report's methodology
matches the approved protocol exactly.
"""
from __future__ import annotations

from flask import Blueprint, g, jsonify, request
from sqlalchemy import func, select

from audit import write_audit, verify_and_sign
from models import (
    AuditLog, Organization, Signature, StudyProtocol, StudyReport, User, utcnow,
    PROTOCOL_DRAFT, PROTOCOL_SUBMITTED, PROTOCOL_APPROVED, PROTOCOL_REJECTED,
    PROTOCOL_VOIDED, PROTOCOL_REVIEW_ROLES,
    ROLE_ORG_ADMIN, ROLE_QA, ROLE_SD,
)
from routes.reports import _next_report_no
from security import login_required, org_role, can_use_org_data

bp = Blueprint("protocols", __name__, url_prefix="/api/orgs/<int:org_id>/protocols")

_MAXLEN = {"title": 200, "study_type": 40}
_SECTION_MAXLEN = 20000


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


def _write_guard(db, org_id: int):
    org = _active_org(db, org_id)
    if org is None:
        return None, (jsonify(ok=False, error="组织不存在"), 404)
    if not can_use_org_data(db, g.user, org_id):
        return None, (jsonify(ok=False, error="forbidden"), 403)
    return org, None


def _can_review(db, org_id: int, protocol: StudyProtocol) -> bool:
    return (org_role(db, g.user, org_id) in PROTOCOL_REVIEW_ROLES
            and protocol.created_by != g.user.id)


def _clean_fields(data: dict) -> dict:
    out = {}
    for f in StudyProtocol.FIELDS:
        if f in data:
            v = data[f]
            s = "" if v is None else str(v)
            limit = _MAXLEN.get(f, _SECTION_MAXLEN)
            out[f] = s.strip()[:limit] if f in _MAXLEN else s[:limit]
    return out


def _next_protocol_no(db, org: Organization) -> str:
    year = utcnow().year
    prefix = f"PRO-{org.org_code}-{year}-"
    count = db.execute(
        select(func.count()).select_from(StudyProtocol).where(
            StudyProtocol.org_id == org.id,
            StudyProtocol.protocol_no.like(prefix + "%"),
        )
    ).scalar() or 0
    return f"{prefix}{count + 1:04d}"


def _get_protocol(db, org_id: int, protocol_id: int) -> StudyProtocol | None:
    p = db.get(StudyProtocol, protocol_id)
    if p is None or p.is_deleted or p.org_id != org_id:
        return None
    return p


def _signatures(db, protocol_id: int):
    rows = db.execute(
        select(Signature).where(
            Signature.record_type == "study_protocol",
            Signature.record_id == str(protocol_id),
        ).order_by(Signature.signed_at.asc(), Signature.id.asc())
    ).scalars().all()
    return [s.to_dict() for s in rows]


def _user_name(db, user_id) -> str:
    if not user_id:
        return ""
    u = db.get(User, user_id)
    return (u.display_name or u.username) if u else ""


@bp.get("")
@login_required
def list_protocols(org_id: int):
    db = g.db
    _, err = _read_guard(db, org_id)
    if err:
        return err
    rows = db.execute(
        select(StudyProtocol).where(StudyProtocol.org_id == org_id,
                                    StudyProtocol.deleted_at.is_(None))
        .order_by(StudyProtocol.created_at.desc(), StudyProtocol.id.desc())
    ).scalars().all()
    return jsonify(
        ok=True,
        items=[p.to_dict(include_sections=False) for p in rows],
        canWrite=can_use_org_data(db, g.user, org_id),
        canReview=org_role(db, g.user, org_id) in PROTOCOL_REVIEW_ROLES,
    )


@bp.post("")
@login_required
def create_protocol(org_id: int):
    db = g.db
    org, err = _write_guard(db, org_id)
    if err:
        return err
    fields = _clean_fields(request.get_json(silent=True) or {})
    if not fields.get("title"):
        return jsonify(ok=False, error="方案标题不能为空"), 400
    protocol = StudyProtocol(
        org_id=org_id, protocol_no=_next_protocol_no(db, org),
        created_by=g.user.id, version=1, **fields,
    )
    db.add(protocol)
    db.flush()
    write_audit(db, actor=g.user, action="protocol.create", entity_type="study_protocol",
                entity_id=protocol.id, org_id=org_id, after=protocol.to_dict())
    db.commit()
    return jsonify(ok=True, protocol=protocol.to_dict()), 201


@bp.get("/<int:protocol_id>")
@login_required
def get_protocol(org_id: int, protocol_id: int):
    db = g.db
    _, err = _read_guard(db, org_id)
    if err:
        return err
    protocol = _get_protocol(db, org_id, protocol_id)
    if protocol is None:
        return jsonify(ok=False, error="方案不存在"), 404
    d = protocol.to_dict()
    d["createdByName"] = _user_name(db, protocol.created_by)
    d["reviewedByName"] = _user_name(db, protocol.reviewed_by)
    return jsonify(
        ok=True, protocol=d, signatures=_signatures(db, protocol_id),
        canWrite=can_use_org_data(db, g.user, org_id),
        canReview=_can_review(db, org_id, protocol),
        canVoid=org_role(db, g.user, org_id) in PROTOCOL_REVIEW_ROLES,
        canAudit=org_role(db, g.user, org_id) in (ROLE_ORG_ADMIN, ROLE_QA, ROLE_SD),
        isAuthor=protocol.created_by == g.user.id,
        sectionLabels=[{"field": f, "label": l} for f, l in StudyProtocol.SECTION_LABELS],
    )


@bp.patch("/<int:protocol_id>")
@login_required
def update_protocol(org_id: int, protocol_id: int):
    db = g.db
    _, err = _write_guard(db, org_id)
    if err:
        return err
    protocol = _get_protocol(db, org_id, protocol_id)
    if protocol is None:
        return jsonify(ok=False, error="方案不存在"), 404
    if protocol.created_by != g.user.id:
        return jsonify(ok=False, error="只能修改自己编写的方案"), 403
    if protocol.status not in (PROTOCOL_DRAFT, PROTOCOL_REJECTED):
        return jsonify(ok=False, error="已提交/已批准的方案不可修改"), 409
    fields = _clean_fields(request.get_json(silent=True) or {})
    if not fields:
        return jsonify(ok=False, error="没有要更新的字段"), 400
    if "title" in fields and not fields["title"]:
        return jsonify(ok=False, error="方案标题不能为空"), 400
    before = protocol.to_dict()
    for k, v in fields.items():
        setattr(protocol, k, v)
    protocol.version = (protocol.version or 1) + 1
    write_audit(db, actor=g.user, action="protocol.update", entity_type="study_protocol",
                entity_id=protocol.id, org_id=org_id, before=before, after=protocol.to_dict())
    db.commit()
    return jsonify(ok=True, protocol=protocol.to_dict())


@bp.post("/<int:protocol_id>/submit")
@login_required
def submit_protocol(org_id: int, protocol_id: int):
    db = g.db
    _, err = _write_guard(db, org_id)
    if err:
        return err
    protocol = _get_protocol(db, org_id, protocol_id)
    if protocol is None:
        return jsonify(ok=False, error="方案不存在"), 404
    if protocol.created_by != g.user.id:
        return jsonify(ok=False, error="只能提交自己编写的方案"), 403
    if protocol.status not in (PROTOCOL_DRAFT, PROTOCOL_REJECTED):
        return jsonify(ok=False, error="当前状态不可提交"), 409
    if not protocol.methods.strip():
        return jsonify(ok=False, error="试验方法为空，不能提交审核"), 400
    before = protocol.to_dict()
    protocol.status = PROTOCOL_SUBMITTED
    protocol.submitted_at = utcnow()
    protocol.version = (protocol.version or 1) + 1
    write_audit(db, actor=g.user, action="protocol.submit", entity_type="study_protocol",
                entity_id=protocol.id, org_id=org_id, before=before, after=protocol.to_dict())
    db.commit()
    return jsonify(ok=True, protocol=protocol.to_dict())


@bp.post("/<int:protocol_id>/review")
@login_required
def review_protocol(org_id: int, protocol_id: int):
    db = g.db
    _, err = _read_guard(db, org_id)
    if err:
        return err
    protocol = _get_protocol(db, org_id, protocol_id)
    if protocol is None:
        return jsonify(ok=False, error="方案不存在"), 404
    if not _can_review(db, org_id, protocol):
        return jsonify(ok=False, error="仅 SD / 组织管理员可审核，且不能审核自己编写的方案"), 403
    if protocol.status != PROTOCOL_SUBMITTED:
        return jsonify(ok=False, error="仅待审核的方案可执行审核"), 409
    data = request.get_json(silent=True) or {}
    decision = str(data.get("decision", "")).strip()
    comment = str(data.get("comment", "")).strip()[:2000]
    if decision not in ("approve", "reject"):
        return jsonify(ok=False, error="无效的审核决定"), 400
    before = protocol.to_dict()
    if decision == "reject":
        if not comment:
            return jsonify(ok=False, error="退回必须填写审核意见"), 400
        protocol.status = PROTOCOL_REJECTED
        action = "protocol.reject"
    else:
        if not verify_and_sign(db, user=g.user, password=str(data.get("password", "")),
                               record_type="study_protocol", record_id=protocol.id,
                               meaning="方案批准"):
            return jsonify(ok=False, error="密码不正确，批准取消"), 400
        protocol.status = PROTOCOL_APPROVED
        action = "protocol.approve"
    protocol.review_comment = comment
    protocol.reviewed_by = g.user.id
    protocol.reviewed_at = utcnow()
    protocol.version = (protocol.version or 1) + 1
    write_audit(db, actor=g.user, action=action, entity_type="study_protocol",
                entity_id=protocol.id, org_id=org_id, before=before,
                after=protocol.to_dict(), reason=comment)
    db.commit()
    return jsonify(ok=True, protocol=protocol.to_dict(), signatures=_signatures(db, protocol.id))


@bp.post("/<int:protocol_id>/void")
@login_required
def void_protocol(org_id: int, protocol_id: int):
    db = g.db
    _, err = _read_guard(db, org_id)
    if err:
        return err
    protocol = _get_protocol(db, org_id, protocol_id)
    if protocol is None:
        return jsonify(ok=False, error="方案不存在"), 404
    if org_role(db, g.user, org_id) not in PROTOCOL_REVIEW_ROLES:
        return jsonify(ok=False, error="仅 SD / 组织管理员可作废方案"), 403
    if protocol.status == PROTOCOL_VOIDED:
        return jsonify(ok=False, error="方案已作废"), 409
    data = request.get_json(silent=True) or {}
    reason = str(data.get("reason", "")).strip()[:2000]
    if not reason:
        return jsonify(ok=False, error="作废必须填写原因"), 400
    before = protocol.to_dict()
    if not verify_and_sign(db, user=g.user, password=str(data.get("password", "")),
                           record_type="study_protocol", record_id=protocol.id,
                           meaning="方案作废"):
        return jsonify(ok=False, error="密码不正确，作废取消"), 400
    protocol.status = PROTOCOL_VOIDED
    protocol.void_reason = reason
    protocol.version = (protocol.version or 1) + 1
    write_audit(db, actor=g.user, action="protocol.void", entity_type="study_protocol",
                entity_id=protocol.id, org_id=org_id, before=before,
                after=protocol.to_dict(), reason=reason)
    db.commit()
    return jsonify(ok=True, protocol=protocol.to_dict())


@bp.post("/<int:protocol_id>/to-report")
@login_required
def protocol_to_report(org_id: int, protocol_id: int):
    db = g.db
    org, err = _write_guard(db, org_id)
    if err:
        return err
    protocol = _get_protocol(db, org_id, protocol_id)
    if protocol is None:
        return jsonify(ok=False, error="方案不存在"), 404
    if protocol.status != PROTOCOL_APPROVED:
        return jsonify(ok=False, error="仅已批准的方案可生成报告"), 409
    data = request.get_json(silent=True) or {}
    title = str(data.get("title", "")).strip()[:200] or protocol.title
    report = StudyReport(
        org_id=org_id, report_no=_next_report_no(db, org), title=title,
        study_type=protocol.study_type, created_by=g.user.id, version=1,
        protocol_id=protocol.id,
        **{f: getattr(protocol, f) for f in StudyProtocol.REPORT_SHARED_FIELDS},
    )
    db.add(report)
    db.flush()
    write_audit(db, actor=g.user, action="report.create", entity_type="study_report",
                entity_id=report.id, org_id=org_id, after=report.to_dict(),
                reason=f"基于已批准方案 {protocol.protocol_no} 创建")
    db.commit()
    return jsonify(ok=True, report=report.to_dict(), protocolNo=protocol.protocol_no), 201


@bp.get("/<int:protocol_id>/audit")
@login_required
def protocol_audit(org_id: int, protocol_id: int):
    db = g.db
    org = _active_org(db, org_id)
    if org is None:
        return jsonify(ok=False, error="组织不存在"), 404
    if org_role(db, g.user, org_id) not in (ROLE_ORG_ADMIN, ROLE_QA, ROLE_SD):
        return jsonify(ok=False, error="forbidden"), 403
    protocol = _get_protocol(db, org_id, protocol_id)
    if protocol is None:
        return jsonify(ok=False, error="方案不存在"), 404
    rows = db.execute(
        select(AuditLog).where(
            AuditLog.entity_type == "study_protocol",
            AuditLog.entity_id == str(protocol_id),
        ).order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
    ).scalars().all()
    return jsonify(ok=True, entries=[r.to_dict() for r in rows],
                   signatures=_signatures(db, protocol_id))
