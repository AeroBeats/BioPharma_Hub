"""Org-scoped GLP study report routes.

Read access: any org member (including QA, read-only — GLP segregation).
Write access (drafts): org_admin / sd / member.
Finalize/void: org_admin / sd only, with password re-auth recorded as an
e-signature (21 CFR Part 11 style, see audit.verify_and_sign).
Every change bumps `version` and writes an AuditLog entry with before/after snapshots.

Raw-data attachments are append-only: files are stored on disk under UUID names
and never overwritten; a "modification" uploads a new version and marks the old
one superseded. SHA-256 fingerprints are locked into the finalize audit snapshot.
"""
from __future__ import annotations

import hashlib
import os
import uuid
from pathlib import Path

from flask import Blueprint, g, jsonify, request, send_file
from sqlalchemy import func, select

from audit import write_audit, verify_and_sign
from config import Config
from models import (
    AuditLog, Organization, ReportAttachment, Signature, StudyProtocol, StudyReport,
    User, utcnow,
    ATTACHMENT_ALLOWED_EXTS,
    REPORT_DRAFT, REPORT_FINALIZED, REPORT_VOIDED, REPORT_SIGN_ROLES,
    ROLE_ORG_ADMIN, ROLE_QA, ROLE_SD,
)
from security import login_required, org_role, can_use_org_data

bp = Blueprint("reports", __name__, url_prefix="/api/orgs/<int:org_id>/reports")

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


def _sign_guard(db, org_id: int):
    org = _active_org(db, org_id)
    if org is None:
        return None, (jsonify(ok=False, error="组织不存在"), 404)
    if org_role(db, g.user, org_id) not in REPORT_SIGN_ROLES:
        return None, (jsonify(ok=False, error="仅研究负责人（SD）或组织管理员可执行此操作"), 403)
    return org, None


def _clean_fields(data: dict) -> dict:
    out = {}
    for f in StudyReport.FIELDS:
        if f in data:
            v = data[f]
            s = "" if v is None else str(v)
            limit = _MAXLEN.get(f, _SECTION_MAXLEN)
            out[f] = s.strip()[:limit] if f in _MAXLEN else s[:limit]
    return out


def _next_report_no(db, org: Organization) -> str:
    year = utcnow().year
    prefix = f"RPT-{org.org_code}-{year}-"
    count = db.execute(
        select(func.count()).select_from(StudyReport).where(
            StudyReport.org_id == org.id,
            StudyReport.report_no.like(prefix + "%"),
        )
    ).scalar() or 0
    return f"{prefix}{count + 1:04d}"


def _get_report(db, org_id: int, report_id: int) -> StudyReport | None:
    r = db.get(StudyReport, report_id)
    if r is None or r.is_deleted or r.org_id != org_id:
        return None
    return r


def _signatures(db, report_id: int):
    rows = db.execute(
        select(Signature).where(
            Signature.record_type == "study_report",
            Signature.record_id == str(report_id),
        ).order_by(Signature.signed_at.asc(), Signature.id.asc())
    ).scalars().all()
    return [s.to_dict() for s in rows]


# ── Raw-data attachments ─────────────────────────────────────────────

def _raw_dir() -> Path:
    p = Path(Config.RAW_DATA_DIR)
    p.mkdir(parents=True, exist_ok=True)
    return p


def _allowed_ext(name: str) -> str:
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    return ext if ext in ATTACHMENT_ALLOWED_EXTS else ""


def _get_attachment(db, org_id: int, report_id: int, att_id: int) -> ReportAttachment | None:
    a = db.get(ReportAttachment, att_id)
    if a is None or a.is_deleted or a.report_id != report_id or a.org_id != org_id:
        return None
    return a


def _attachment_rows(db, report_id: int):
    return db.execute(
        select(ReportAttachment).where(
            ReportAttachment.report_id == report_id,
            ReportAttachment.deleted_at.is_(None),
        ).order_by(ReportAttachment.created_at.asc(), ReportAttachment.id.asc())
    ).scalars().all()


def _attachment_dicts(db, rows) -> list:
    out = []
    for a in rows:
        d = a.to_dict()
        u = db.get(User, a.created_by) if a.created_by else None
        d["uploadedByName"] = (u.display_name or u.username) if u else ""
        out.append(d)
    return out


def _manifest(db, report_id: int) -> list:
    """Current (non-superseded) attachments, as locked into the finalize snapshot."""
    return [{"id": a.id, "originalName": a.original_name,
             "sha256": a.sha256, "sizeBytes": a.size_bytes}
            for a in _attachment_rows(db, report_id) if not a.superseded]


@bp.get("")
@login_required
def list_reports(org_id: int):
    db = g.db
    _, err = _read_guard(db, org_id)
    if err:
        return err
    rows = db.execute(
        select(StudyReport).where(StudyReport.org_id == org_id,
                                  StudyReport.deleted_at.is_(None))
        .order_by(StudyReport.created_at.desc(), StudyReport.id.desc())
    ).scalars().all()
    return jsonify(
        ok=True,
        items=[r.to_dict(include_sections=False) for r in rows],
        canWrite=can_use_org_data(db, g.user, org_id),
        canSign=org_role(db, g.user, org_id) in REPORT_SIGN_ROLES,
    )


@bp.post("")
@login_required
def create_report(org_id: int):
    db = g.db
    org, err = _write_guard(db, org_id)
    if err:
        return err
    data = request.get_json(silent=True) or {}
    fields = _clean_fields(data)
    if not fields.get("title"):
        return jsonify(ok=False, error="报告标题不能为空"), 400
    report = StudyReport(
        org_id=org_id, report_no=_next_report_no(db, org),
        created_by=g.user.id, version=1, **fields,
    )
    db.add(report)
    db.flush()
    write_audit(db, actor=g.user, action="report.create", entity_type="study_report",
                entity_id=report.id, org_id=org_id, after=report.to_dict())
    db.commit()
    return jsonify(ok=True, report=report.to_dict()), 201


@bp.get("/<int:report_id>")
@login_required
def get_report(org_id: int, report_id: int):
    db = g.db
    _, err = _read_guard(db, org_id)
    if err:
        return err
    report = _get_report(db, org_id, report_id)
    if report is None:
        return jsonify(ok=False, error="报告不存在"), 404
    d = report.to_dict()
    if report.created_by:
        u = db.get(User, report.created_by)
        d["createdByName"] = (u.display_name or u.username) if u else ""
    if report.finalized_by:
        u = db.get(User, report.finalized_by)
        d["finalizedByName"] = (u.display_name or u.username) if u else ""
    if report.protocol_id:
        p = db.get(StudyProtocol, report.protocol_id)
        d["protocolNo"] = p.protocol_no if p else ""
    return jsonify(
        ok=True, report=d, signatures=_signatures(db, report_id),
        attachments=_attachment_dicts(db, _attachment_rows(db, report_id)),
        canWrite=can_use_org_data(db, g.user, org_id),
        canSign=org_role(db, g.user, org_id) in REPORT_SIGN_ROLES,
        sectionLabels=[{"field": f, "label": l} for f, l in StudyReport.SECTION_LABELS],
    )


@bp.patch("/<int:report_id>")
@login_required
def update_report(org_id: int, report_id: int):
    db = g.db
    _, err = _write_guard(db, org_id)
    if err:
        return err
    report = _get_report(db, org_id, report_id)
    if report is None:
        return jsonify(ok=False, error="报告不存在"), 404
    if report.status != REPORT_DRAFT:
        return jsonify(ok=False, error="已定稿/作废的报告不可修改"), 409
    fields = _clean_fields(request.get_json(silent=True) or {})
    if not fields:
        return jsonify(ok=False, error="没有要更新的字段"), 400
    if "title" in fields and not fields["title"]:
        return jsonify(ok=False, error="报告标题不能为空"), 400
    before = report.to_dict()
    for k, v in fields.items():
        setattr(report, k, v)
    report.version = (report.version or 1) + 1
    write_audit(db, actor=g.user, action="report.update", entity_type="study_report",
                entity_id=report.id, org_id=org_id, before=before, after=report.to_dict())
    db.commit()
    return jsonify(ok=True, report=report.to_dict())


@bp.post("/<int:report_id>/finalize")
@login_required
def finalize_report(org_id: int, report_id: int):
    db = g.db
    _, err = _sign_guard(db, org_id)
    if err:
        return err
    report = _get_report(db, org_id, report_id)
    if report is None:
        return jsonify(ok=False, error="报告不存在"), 404
    if report.status != REPORT_DRAFT:
        return jsonify(ok=False, error="仅草稿可定稿"), 409
    if not report.results.strip():
        return jsonify(ok=False, error="试验结果为空，不能定稿"), 400
    password = str((request.get_json(silent=True) or {}).get("password", ""))
    before = report.to_dict()
    if not verify_and_sign(db, user=g.user, password=password,
                           record_type="study_report", record_id=report.id,
                           meaning="报告定稿"):
        return jsonify(ok=False, error="密码不正确，定稿取消"), 400
    report.status = REPORT_FINALIZED
    report.finalized_at = utcnow()
    report.finalized_by = g.user.id
    report.version = (report.version or 1) + 1
    manifest = _manifest(db, report.id)
    write_audit(db, actor=g.user, action="report.finalize", entity_type="study_report",
                entity_id=report.id, org_id=org_id, before=before,
                after={**report.to_dict(), "attachments": manifest})
    db.commit()
    return jsonify(ok=True, report=report.to_dict(), attachments=manifest,
                   signatures=_signatures(db, report.id))


@bp.post("/<int:report_id>/void")
@login_required
def void_report(org_id: int, report_id: int):
    db = g.db
    _, err = _sign_guard(db, org_id)
    if err:
        return err
    report = _get_report(db, org_id, report_id)
    if report is None:
        return jsonify(ok=False, error="报告不存在"), 404
    if report.status == REPORT_VOIDED:
        return jsonify(ok=False, error="报告已作废"), 409
    data = request.get_json(silent=True) or {}
    reason = str(data.get("reason", "")).strip()[:2000]
    if not reason:
        return jsonify(ok=False, error="作废必须填写原因"), 400
    before = report.to_dict()
    if not verify_and_sign(db, user=g.user, password=str(data.get("password", "")),
                           record_type="study_report", record_id=report.id,
                           meaning="报告作废"):
        return jsonify(ok=False, error="密码不正确，作废取消"), 400
    report.status = REPORT_VOIDED
    report.void_reason = reason
    report.version = (report.version or 1) + 1
    write_audit(db, actor=g.user, action="report.void", entity_type="study_report",
                entity_id=report.id, org_id=org_id, before=before,
                after=report.to_dict(), reason=reason)
    db.commit()
    return jsonify(ok=True, report=report.to_dict())


@bp.get("/<int:report_id>/audit")
@login_required
def report_audit(org_id: int, report_id: int):
    db = g.db
    org = _active_org(db, org_id)
    if org is None:
        return jsonify(ok=False, error="组织不存在"), 404
    if org_role(db, g.user, org_id) not in (ROLE_ORG_ADMIN, ROLE_QA, ROLE_SD):
        return jsonify(ok=False, error="forbidden"), 403
    report = _get_report(db, org_id, report_id)
    if report is None:
        return jsonify(ok=False, error="报告不存在"), 404
    rows = db.execute(
        select(AuditLog).where(
            AuditLog.entity_type == "study_report",
            AuditLog.entity_id == str(report_id),
        ).order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
    ).scalars().all()
    return jsonify(ok=True, entries=[r.to_dict() for r in rows],
                   signatures=_signatures(db, report_id))


@bp.get("/<int:report_id>/attachments")
@login_required
def list_attachments(org_id: int, report_id: int):
    db = g.db
    _, err = _read_guard(db, org_id)
    if err:
        return err
    report = _get_report(db, org_id, report_id)
    if report is None:
        return jsonify(ok=False, error="报告不存在"), 404
    return jsonify(
        ok=True,
        attachments=_attachment_dicts(db, _attachment_rows(db, report_id)),
        canWrite=can_use_org_data(db, g.user, org_id) and report.status == REPORT_DRAFT,
    )


@bp.post("/<int:report_id>/attachments")
@login_required
def upload_attachment(org_id: int, report_id: int):
    db = g.db
    _, err = _write_guard(db, org_id)
    if err:
        return err
    report = _get_report(db, org_id, report_id)
    if report is None:
        return jsonify(ok=False, error="报告不存在"), 404
    if report.status != REPORT_DRAFT:
        return jsonify(ok=False, error="已定稿/作废的报告不可修改附件"), 409
    f = request.files.get("file")
    if f is None or not (f.filename or "").strip():
        return jsonify(ok=False, error="未选择文件"), 400
    original = os.path.basename(f.filename.strip())[:255]
    ext = _allowed_ext(original)
    if not ext:
        return jsonify(ok=False,
                       error=f"不支持的文件类型，仅允许：{', '.join(ATTACHMENT_ALLOWED_EXTS)}"), 400
    max_bytes = Config.RAW_DATA_MAX_MB * 1024 * 1024
    if request.content_length and request.content_length > max_bytes + 1024 * 1024:
        return jsonify(ok=False, error=f"文件超过 {Config.RAW_DATA_MAX_MB}MB 上限"), 400

    replaces = None
    rid_raw = (request.form.get("replaces") or "").strip()
    if rid_raw:
        try:
            rid = int(rid_raw)
        except ValueError:
            rid = -1
        replaces = _get_attachment(db, org_id, report_id, rid)
        if replaces is None or replaces.superseded:
            return jsonify(ok=False, error="要替换的附件不存在或已被替换"), 400

    stored = f"{uuid.uuid4().hex}.{ext}"
    path = _raw_dir() / stored
    h = hashlib.sha256()
    size = 0
    try:
        with open(path, "wb") as out:
            while True:
                chunk = f.stream.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > max_bytes:
                    raise ValueError
                h.update(chunk)
                out.write(chunk)
    except ValueError:
        path.unlink(missing_ok=True)
        return jsonify(ok=False, error=f"文件超过 {Config.RAW_DATA_MAX_MB}MB 上限"), 400
    if size == 0:
        path.unlink(missing_ok=True)
        return jsonify(ok=False, error="文件为空"), 400

    att = ReportAttachment(
        org_id=org_id, report_id=report_id, stored_name=stored,
        original_name=original, size_bytes=size, sha256=h.hexdigest(),
        replaces_id=replaces.id if replaces else None, created_by=g.user.id,
    )
    db.add(att)
    if replaces:
        replaces.superseded = True
    db.flush()
    write_audit(db, actor=g.user, action="attachment.upload", entity_type="study_report",
                entity_id=report.id, org_id=org_id, after=att.to_dict(),
                reason=f"替换附件 #{replaces.id}（{replaces.original_name}）" if replaces else "")
    db.commit()
    return jsonify(ok=True, attachment=att.to_dict()), 201


@bp.get("/<int:report_id>/attachments/<int:att_id>/download")
@login_required
def download_attachment(org_id: int, report_id: int, att_id: int):
    db = g.db
    _, err = _read_guard(db, org_id)
    if err:
        return err
    att = _get_attachment(db, org_id, report_id, att_id)
    if att is None:
        return jsonify(ok=False, error="附件不存在"), 404
    path = _raw_dir() / att.stored_name
    if not path.is_file():
        return jsonify(ok=False, error="原始文件缺失，请联系管理员"), 500
    write_audit(db, actor=g.user, action="attachment.download", entity_type="study_report",
                entity_id=report_id, org_id=org_id, after=att.to_dict())
    db.commit()
    return send_file(path, as_attachment=True, download_name=att.original_name)


@bp.delete("/<int:report_id>/attachments/<int:att_id>")
@login_required
def delete_attachment(org_id: int, report_id: int, att_id: int):
    db = g.db
    _, err = _write_guard(db, org_id)
    if err:
        return err
    report = _get_report(db, org_id, report_id)
    if report is None:
        return jsonify(ok=False, error="报告不存在"), 404
    if report.status != REPORT_DRAFT:
        return jsonify(ok=False, error="已定稿/作废的报告不可修改附件"), 409
    att = _get_attachment(db, org_id, report_id, att_id)
    if att is None:
        return jsonify(ok=False, error="附件不存在"), 404
    reason = str((request.get_json(silent=True) or {}).get("reason", "")).strip()[:2000]
    if not reason:
        return jsonify(ok=False, error="移除附件必须填写原因"), 400
    before = att.to_dict()
    # Soft delete only — the physical file stays on disk per GLP retention rules.
    att.deleted_at = utcnow()
    write_audit(db, actor=g.user, action="attachment.delete", entity_type="study_report",
                entity_id=report_id, org_id=org_id, before=before,
                after=att.to_dict(), reason=reason)
    db.commit()
    return jsonify(ok=True)
