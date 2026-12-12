"""Org-scoped QA review workflow (GLP QA 审核工作流).

Two entities: QAPlan (scheduled audits) and QACase (deviation /
nonconformance / CAPA / audit finding). Case lifecycle is
open → investigating → reviewing → closed; advancing requires SD/QA/admin,
closing is QA/admin-only with a mandatory reason and e-signature. Findings
link back to their audit plan, so a plan's outcome is the set of its cases.
Every transition is written to the append-only audit log.
"""
from __future__ import annotations

from flask import Blueprint, g, jsonify, request
from sqlalchemy import func, select

from audit import write_audit, verify_and_sign
from models import (
    AuditLog, Membership, Organization, QACase, QAPlan, Signature, User, utcnow,
    QA_KINDS, QA_STATUSES, QA_SEVERITIES, QA_OPEN, QA_INVESTIGATING, QA_REVIEWING,
    QA_CLOSED, QA_REVIEW_ROLES, QA_ADVANCE_ROLES, QA_PLAN_STATUSES, QA_PLAN_COMPLETED,
    QA_ENTITY_TYPES,
    ROLE_ORG_ADMIN, ROLE_QA, ROLE_SD,
)
from security import login_required, org_role, can_use_org_data

bp = Blueprint("qa", __name__, url_prefix="/api/orgs/<int:org_id>/qa")

_DESC_MAXLEN = 20000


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


def _review_guard(db, org_id: int):
    org = _active_org(db, org_id)
    if org is None:
        return None, (jsonify(ok=False, error="组织不存在"), 404)
    if org_role(db, g.user, org_id) not in QA_REVIEW_ROLES:
        return None, (jsonify(ok=False, error="仅 QA / 组织管理员可执行此操作"), 403)
    return org, None


def _can_audit(db, org_id: int) -> bool:
    return org_role(db, g.user, org_id) in (ROLE_ORG_ADMIN, ROLE_QA, ROLE_SD)


def _user_name(db, user_id) -> str:
    if not user_id:
        return ""
    u = db.get(User, user_id)
    return (u.display_name or u.username) if u else ""


def _next_no(db, org: Organization, model, col, prefix: str) -> str:
    year = utcnow().year
    pat = f"{prefix}-{org.org_code}-{year}-"
    count = db.execute(
        select(func.count()).select_from(model).where(
            model.org_id == org.id, col.like(pat + "%"),
        )
    ).scalar() or 0
    return f"{pat}{count + 1:04d}"


def _get_case(db, org_id: int, case_id: int) -> QACase | None:
    c = db.get(QACase, case_id)
    if c is None or c.is_deleted or c.org_id != org_id:
        return None
    return c


def _get_plan(db, org_id: int, plan_id: int) -> QAPlan | None:
    p = db.get(QAPlan, plan_id)
    if p is None or p.is_deleted or p.org_id != org_id:
        return None
    return p


def _signatures(db, case_id: int):
    rows = db.execute(
        select(Signature).where(
            Signature.record_type == "qa_case",
            Signature.record_id == str(case_id),
        ).order_by(Signature.signed_at.asc(), Signature.id.asc())
    ).scalars().all()
    return [s.to_dict() for s in rows]


def _case_dict(db, c: QACase) -> dict:
    d = c.to_dict()
    d["raisedByName"] = _user_name(db, c.raised_by)
    if c.plan_id:
        p = db.get(QAPlan, c.plan_id)
        d["planNo"] = p.plan_no if p else ""
    else:
        d["planNo"] = ""
    return d


def _plan_dict(db, p: QAPlan) -> dict:
    d = p.to_dict()
    d["auditorName"] = _user_name(db, p.auditor_id)
    d["findingCount"] = db.execute(
        select(func.count()).select_from(QACase).where(
            QACase.plan_id == p.id, QACase.deleted_at.is_(None))
    ).scalar() or 0
    return d


# 允许的状态推进（只向前，不回退；关闭走 transition 的专门校验）
_TRANSITIONS = {
    QA_OPEN: (QA_INVESTIGATING,),
    QA_INVESTIGATING: (QA_REVIEWING,),
    QA_REVIEWING: (QA_CLOSED,),
    QA_CLOSED: (),
}


@bp.get("")
@login_required
def list_qa(org_id: int):
    db = g.db
    _, err = _read_guard(db, org_id)
    if err:
        return err
    role = org_role(db, g.user, org_id)
    cases = db.execute(
        select(QACase).where(QACase.org_id == org_id, QACase.deleted_at.is_(None))
        .order_by(QACase.created_at.desc(), QACase.id.desc())
    ).scalars().all()
    plans = db.execute(
        select(QAPlan).where(QAPlan.org_id == org_id, QAPlan.deleted_at.is_(None))
        .order_by(QAPlan.created_at.desc(), QAPlan.id.desc())
    ).scalars().all()
    return jsonify(
        ok=True,
        cases=[_case_dict(db, c) for c in cases],
        plans=[_plan_dict(db, p) for p in plans],
        canRaise=can_use_org_data(db, g.user, org_id),
        canAdvance=role in QA_ADVANCE_ROLES,
        canReview=role in QA_REVIEW_ROLES,
        canAudit=_can_audit(db, org_id),
        kinds=list(QA_KINDS), statuses=list(QA_STATUSES),
        severities=list(QA_SEVERITIES), entityTypes=list(QA_ENTITY_TYPES),
        planStatuses=list(QA_PLAN_STATUSES),
    )


@bp.post("/plans")
@login_required
def create_plan(org_id: int):
    db = g.db
    org, err = _review_guard(db, org_id)
    if err:
        return err
    data = request.get_json(silent=True) or {}
    title = str(data.get("title", "")).strip()[:200]
    if not title:
        return jsonify(ok=False, error="审计计划标题不能为空"), 400
    auditor_id = data.get("auditorId")
    if auditor_id:
        auditor_id = int(auditor_id)
        m = db.execute(
            select(Membership).where(Membership.org_id == org_id,
                                     Membership.user_id == auditor_id,
                                     Membership.deleted_at.is_(None))
        ).scalars().first()
        if m is None:
            return jsonify(ok=False, error="审计人必须是本组织在册成员"), 400
    else:
        auditor_id = None
    plan = QAPlan(
        org_id=org_id, plan_no=_next_no(db, org, QAPlan, QAPlan.plan_no, "QAP"),
        title=title,
        scope=str(data.get("scope", ""))[:_DESC_MAXLEN],
        planned_date=str(data.get("plannedDate", "")).strip()[:32],
        auditor_id=auditor_id, created_by=g.user.id, version=1,
    )
    db.add(plan)
    db.flush()
    write_audit(db, actor=g.user, action="qa.plan.create", entity_type="qa_plan",
                entity_id=plan.id, org_id=org_id, after=plan.to_dict())
    db.commit()
    return jsonify(ok=True, plan=plan.to_dict()), 201


@bp.patch("/plans/<int:plan_id>")
@login_required
def update_plan(org_id: int, plan_id: int):
    db = g.db
    _, err = _review_guard(db, org_id)
    if err:
        return err
    plan = _get_plan(db, org_id, plan_id)
    if plan is None:
        return jsonify(ok=False, error="审计计划不存在"), 404
    data = request.get_json(silent=True) or {}
    before = plan.to_dict()
    if "title" in data:
        title = str(data.get("title", "")).strip()[:200]
        if not title:
            return jsonify(ok=False, error="审计计划标题不能为空"), 400
        plan.title = title
    if "scope" in data:
        plan.scope = str(data.get("scope", ""))[:_DESC_MAXLEN]
    if "plannedDate" in data:
        plan.planned_date = str(data.get("plannedDate", "")).strip()[:32]
    if "auditorId" in data:
        aid = data.get("auditorId")
        if aid:
            aid = int(aid)
            m = db.execute(
                select(Membership).where(Membership.org_id == org_id,
                                         Membership.user_id == aid,
                                         Membership.deleted_at.is_(None))
            ).scalars().first()
            if m is None:
                return jsonify(ok=False, error="审计人必须是本组织在册成员"), 400
            plan.auditor_id = aid
        else:
            plan.auditor_id = None
    if "status" in data and str(data["status"]) in QA_PLAN_STATUSES:
        plan.status = str(data["status"])
        if plan.status == QA_PLAN_COMPLETED and plan.completed_at is None:
            plan.completed_at = utcnow()
    plan.version = (plan.version or 1) + 1
    write_audit(db, actor=g.user, action="qa.plan.update", entity_type="qa_plan",
                entity_id=plan.id, org_id=org_id, before=before, after=plan.to_dict())
    db.commit()
    return jsonify(ok=True, plan=plan.to_dict())


@bp.post("/cases")
@login_required
def create_case(org_id: int):
    db = g.db
    org, err = _read_guard(db, org_id)
    if err:
        return err
    if not can_use_org_data(db, g.user, org_id):
        return jsonify(ok=False, error="forbidden"), 403
    data = request.get_json(silent=True) or {}
    title = str(data.get("title", "")).strip()[:200]
    if not title:
        return jsonify(ok=False, error="标题不能为空"), 400
    kind = str(data.get("kind", "")).strip()
    if kind not in QA_KINDS:
        return jsonify(ok=False, error="无效的类型"), 400
    severity = str(data.get("severity", "minor")).strip()
    if severity not in QA_SEVERITIES:
        return jsonify(ok=False, error="无效的严重程度"), 400
    entity_type = str(data.get("entityType", "")).strip()
    if entity_type and entity_type not in QA_ENTITY_TYPES:
        return jsonify(ok=False, error="无效的关联对象类型"), 400
    plan_id = data.get("planId")
    if plan_id:
        plan = _get_plan(db, org_id, int(plan_id))
        if plan is None:
            return jsonify(ok=False, error="审计计划不存在"), 400
        plan_id = plan.id
    else:
        plan_id = None
    case = QACase(
        org_id=org_id, case_no=_next_no(db, org, QACase, QACase.case_no, "QA"),
        plan_id=plan_id, kind=kind, title=title,
        description=str(data.get("description", ""))[:_DESC_MAXLEN],
        entity_type=entity_type,
        entity_ref=str(data.get("entityRef", "")).strip()[:300],
        severity=severity, status=QA_OPEN, raised_by=g.user.id, version=1,
    )
    db.add(case)
    db.flush()
    write_audit(db, actor=g.user, action="qa.case.create", entity_type="qa_case",
                entity_id=case.id, org_id=org_id, after=case.to_dict())
    db.commit()
    return jsonify(ok=True, case=case.to_dict()), 201


@bp.get("/cases/<int:case_id>")
@login_required
def get_case(org_id: int, case_id: int):
    db = g.db
    _, err = _read_guard(db, org_id)
    if err:
        return err
    case = _get_case(db, org_id, case_id)
    if case is None:
        return jsonify(ok=False, error="案例不存在"), 404
    role = org_role(db, g.user, org_id)
    return jsonify(ok=True, case=_case_dict(db, case), signatures=_signatures(db, case.id),
                   canAdvance=role in QA_ADVANCE_ROLES, canReview=role in QA_REVIEW_ROLES,
                   canAudit=_can_audit(db, org_id))


@bp.patch("/cases/<int:case_id>")
@login_required
def update_case(org_id: int, case_id: int):
    db = g.db
    _, err = _read_guard(db, org_id)
    if err:
        return err
    role = org_role(db, g.user, org_id)
    case = _get_case(db, org_id, case_id)
    if case is None:
        return jsonify(ok=False, error="案例不存在"), 404
    if case.status == QA_CLOSED:
        return jsonify(ok=False, error="已关闭案例不可修改"), 409
    data = request.get_json(silent=True) or {}
    is_reviewer = role in QA_ADVANCE_ROLES
    is_raiser = case.raised_by == g.user.id
    if not (is_reviewer or is_raiser):
        return jsonify(ok=False, error="forbidden"), 403
    before = case.to_dict()
    # 提出人在立案阶段可改标题/描述；调查与措施字段仅 SD/QA/管理员可写
    if is_raiser or is_reviewer:
        if "title" in data:
            title = str(data.get("title", "")).strip()[:200]
            if not title:
                return jsonify(ok=False, error="标题不能为空"), 400
            case.title = title
        if "description" in data:
            case.description = str(data.get("description", ""))[:_DESC_MAXLEN]
        if "severity" in data and str(data["severity"]) in QA_SEVERITIES and is_reviewer:
            case.severity = str(data["severity"])
    if is_reviewer:
        if "investigation" in data:
            case.investigation = str(data.get("investigation", ""))[:_DESC_MAXLEN]
        if "correctiveAction" in data:
            case.corrective_action = str(data.get("correctiveAction", ""))[:_DESC_MAXLEN]
    case.version = (case.version or 1) + 1
    write_audit(db, actor=g.user, action="qa.case.update", entity_type="qa_case",
                entity_id=case.id, org_id=org_id, before=before, after=case.to_dict())
    db.commit()
    return jsonify(ok=True, case=case.to_dict())


@bp.post("/cases/<int:case_id>/transition")
@login_required
def transition_case(org_id: int, case_id: int):
    db = g.db
    _, err = _read_guard(db, org_id)
    if err:
        return err
    role = org_role(db, g.user, org_id)
    case = _get_case(db, org_id, case_id)
    if case is None:
        return jsonify(ok=False, error="案例不存在"), 404
    data = request.get_json(silent=True) or {}
    target = str(data.get("status", "")).strip()
    if target not in _TRANSITIONS.get(case.status, ()):
        return jsonify(ok=False, error=f"不能从 {case.status} 转到 {target or '空状态'}"), 400
    if target == QA_CLOSED:
        if role not in QA_REVIEW_ROLES:
            return jsonify(ok=False, error="仅 QA / 组织管理员可关闭案例"), 403
        reason = str(data.get("reason", "")).strip()[:2000]
        if not reason:
            return jsonify(ok=False, error="关闭必须填写结论"), 400
        if not verify_and_sign(db, user=g.user, password=str(data.get("password", "")),
                               record_type="qa_case", record_id=case.id,
                               meaning="QA案例关闭"):
            return jsonify(ok=False, error="密码不正确，关闭取消"), 400
        before = case.to_dict()
        case.status = QA_CLOSED
        case.close_reason = reason
        case.closed_at = utcnow()
        case.version = (case.version or 1) + 1
        write_audit(db, actor=g.user, action="qa.case.close", entity_type="qa_case",
                    entity_id=case.id, org_id=org_id, before=before,
                    after=case.to_dict(), reason=reason)
        db.commit()
        return jsonify(ok=True, case=case.to_dict())
    if role not in QA_ADVANCE_ROLES:
        return jsonify(ok=False, error="仅 SD / QA / 组织管理员可推进案例"), 403
    before = case.to_dict()
    case.status = target
    note = str(data.get("note", "")).strip()[:2000]
    if note:
        if target == QA_INVESTIGATING:
            case.investigation = note
        elif target == QA_REVIEWING:
            case.corrective_action = note
    case.version = (case.version or 1) + 1
    write_audit(db, actor=g.user, action=f"qa.case.{target}", entity_type="qa_case",
                entity_id=case.id, org_id=org_id, before=before,
                after=case.to_dict(), reason=note or None)
    db.commit()
    return jsonify(ok=True, case=case.to_dict())


@bp.get("/cases/<int:case_id>/audit")
@login_required
def case_audit(org_id: int, case_id: int):
    db = g.db
    org = _active_org(db, org_id)
    if org is None:
        return jsonify(ok=False, error="组织不存在"), 404
    if not _can_audit(db, org_id):
        return jsonify(ok=False, error="forbidden"), 403
    case = _get_case(db, org_id, case_id)
    if case is None:
        return jsonify(ok=False, error="案例不存在"), 404
    rows = db.execute(
        select(AuditLog).where(
            AuditLog.entity_type == "qa_case",
            AuditLog.entity_id == str(case_id),
        ).order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
    ).scalars().all()
    return jsonify(ok=True, entries=[r.to_dict() for r in rows])
