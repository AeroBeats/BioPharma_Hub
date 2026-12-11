"""Org-scoped GLP equipment ledger + calibration/maintenance schedule.

Equipment rows are never deleted: in_use -> maintenance -> retired (reason +
e-signature). Calibration/maintenance events are append-only rows; creating
one refreshes the instrument's last/next calibration dates (audited), and
voiding an event (reason + e-signature) is the only correction path. Overdue
calibration is surfaced in the UI so instruments past their date are not used
for GLP raw-data generation.
"""
from __future__ import annotations

import datetime as dt

from flask import Blueprint, g, jsonify, request
from sqlalchemy import func, select

from audit import write_audit, verify_and_sign
from models import (
    AuditLog, CalibrationRecord, Equipment, Organization, Signature, User, utcnow,
    EQUIP_IN_USE, EQUIP_MAINTENANCE, EQUIP_RETIRED, EQUIP_STATUSES,
    EQUIP_MANAGE_ROLES, CAL_RESULTS,
    ROLE_ORG_ADMIN, ROLE_QA, ROLE_SD,
)
from security import login_required, org_role, can_use_org_data

bp = Blueprint("equipment", __name__, url_prefix="/api/orgs/<int:org_id>/equipment")

_MAXLEN = {"name": 200, "model": 120, "manufacturer": 120, "serial_no": 120,
           "location": 120, "custodian": 100}
_NOTES_MAXLEN = 20000
CAL_KINDS = ("校准", "维护", "维修", "期间核查")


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
    if org_role(db, g.user, org_id) not in EQUIP_MANAGE_ROLES:
        return None, (jsonify(ok=False, error="仅 SD / 组织管理员可管理设备台账"), 403)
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
    for f in Equipment.FIELDS:
        if f in data:
            s = "" if data[f] is None else str(data[f])
            limit = _MAXLEN.get(f, _NOTES_MAXLEN)
            out[f] = s.strip()[:limit] if f in _MAXLEN else s[:limit]
    return out


def _clean_dates(data: dict) -> dict:
    out = {}
    for f in Equipment.DATE_FIELDS:
        key = "".join(w.capitalize() if i else w for i, w in enumerate(f.split("_")))
        if key in data:
            out[f] = _parse_dt(data.get(key))
    return out


def _next_equip_no(db, org: Organization) -> str:
    prefix = f"EQ-{org.org_code}-"
    count = db.execute(
        select(func.count()).select_from(Equipment).where(
            Equipment.org_id == org.id,
            Equipment.equip_no.like(prefix + "%"),
        )
    ).scalar() or 0
    return f"{prefix}{count + 1:04d}"


def _get_equip(db, org_id: int, equip_id: int) -> Equipment | None:
    e = db.get(Equipment, equip_id)
    if e is None or e.is_deleted or e.org_id != org_id:
        return None
    return e


def _user_name(db, user_id) -> str:
    if not user_id:
        return ""
    u = db.get(User, user_id)
    return (u.display_name or u.username) if u else ""


def _signatures(db, equip_id: int):
    rows = db.execute(
        select(Signature).where(
            Signature.record_type == "equipment",
            Signature.record_id == str(equip_id),
        ).order_by(Signature.signed_at.asc(), Signature.id.asc())
    ).scalars().all()
    return [s.to_dict() for s in rows]


def _calibrations(db, equip_id: int):
    rows = db.execute(
        select(CalibrationRecord).where(
            CalibrationRecord.equipment_id == equip_id,
            CalibrationRecord.deleted_at.is_(None),
        ).order_by(CalibrationRecord.performed_date.desc(), CalibrationRecord.id.desc())
    ).scalars().all()
    out = []
    for r in rows:
        d = r.to_dict()
        d["createdByName"] = _user_name(db, r.created_by)
        d["voided"] = bool(r.void_reason)
        out.append(d)
    return out


def _as_naive(d: dt.datetime) -> dt.datetime:
    # SQLite returns naive datetimes while PostgreSQL returns aware ones.
    return d.replace(tzinfo=None) if d.tzinfo else d


def _is_cal_overdue(e: Equipment) -> bool:
    return (e.status != EQUIP_RETIRED and e.next_cal_date is not None
            and _as_naive(e.next_cal_date) < _as_naive(utcnow()))


def _is_maint_overdue(e: Equipment) -> bool:
    return (e.status != EQUIP_RETIRED and e.next_maint_date is not None
            and _as_naive(e.next_maint_date) < _as_naive(utcnow()))


def _decorate(db, e: Equipment) -> dict:
    d = e.to_dict()
    d["createdByName"] = _user_name(db, e.created_by)
    d["calOverdue"] = _is_cal_overdue(e)
    d["maintOverdue"] = _is_maint_overdue(e)
    return d


@bp.get("")
@login_required
def list_equipment(org_id: int):
    db = g.db
    _, err = _read_guard(db, org_id)
    if err:
        return err
    rows = db.execute(
        select(Equipment).where(Equipment.org_id == org_id,
                                Equipment.deleted_at.is_(None))
        .order_by(Equipment.equip_no.asc(), Equipment.id.asc())
    ).scalars().all()
    return jsonify(
        ok=True, items=[_decorate(db, e) for e in rows],
        canManage=org_role(db, g.user, org_id) in EQUIP_MANAGE_ROLES,
        canAudit=_can_audit(db, org_id),
        statuses=list(EQUIP_STATUSES), calKinds=list(CAL_KINDS), calResults=list(CAL_RESULTS),
    )


@bp.post("")
@login_required
def create_equipment(org_id: int):
    db = g.db
    org, err = _manage_guard(db, org_id)
    if err:
        return err
    data = request.get_json(silent=True) or {}
    fields = _clean_fields(data)
    if not fields.get("name"):
        return jsonify(ok=False, error="设备名称不能为空"), 400
    if fields.get("status", EQUIP_IN_USE) not in EQUIP_STATUSES:
        return jsonify(ok=False, error="无效的设备状态"), 400
    equip = Equipment(
        org_id=org_id, equip_no=_next_equip_no(db, org),
        created_by=g.user.id, version=1,
        **fields, **_clean_dates(data),
    )
    db.add(equip)
    db.flush()
    write_audit(db, actor=g.user, action="equipment.create", entity_type="equipment",
                entity_id=equip.id, org_id=org_id, after=equip.to_dict())
    db.commit()
    return jsonify(ok=True, equipment=equip.to_dict()), 201


@bp.get("/<int:equip_id>")
@login_required
def get_equipment(org_id: int, equip_id: int):
    db = g.db
    _, err = _read_guard(db, org_id)
    if err:
        return err
    equip = _get_equip(db, org_id, equip_id)
    if equip is None:
        return jsonify(ok=False, error="设备不存在"), 404
    return jsonify(
        ok=True, equipment=_decorate(db, equip),
        calibrations=_calibrations(db, equip_id),
        signatures=_signatures(db, equip_id),
        canManage=org_role(db, g.user, org_id) in EQUIP_MANAGE_ROLES,
        canRecord=can_use_org_data(db, g.user, org_id),
        canAudit=_can_audit(db, org_id),
    )


@bp.patch("/<int:equip_id>")
@login_required
def update_equipment(org_id: int, equip_id: int):
    db = g.db
    _, err = _manage_guard(db, org_id)
    if err:
        return err
    equip = _get_equip(db, org_id, equip_id)
    if equip is None:
        return jsonify(ok=False, error="设备不存在"), 404
    if equip.status == EQUIP_RETIRED:
        return jsonify(ok=False, error="已停用的设备不可修改"), 409
    data = request.get_json(silent=True) or {}
    fields = _clean_fields(data)
    if "name" in fields and not fields["name"]:
        return jsonify(ok=False, error="设备名称不能为空"), 400
    if "status" in fields and fields["status"] not in (EQUIP_IN_USE, EQUIP_MAINTENANCE):
        return jsonify(ok=False, error="停用请使用「停用」操作"), 400
    fields.update(_clean_dates(data))
    if not fields:
        return jsonify(ok=False, error="没有要更新的字段"), 400
    before = equip.to_dict()
    for k, v in fields.items():
        setattr(equip, k, v)
    equip.version = (equip.version or 1) + 1
    write_audit(db, actor=g.user, action="equipment.update", entity_type="equipment",
                entity_id=equip.id, org_id=org_id, before=before, after=equip.to_dict())
    db.commit()
    return jsonify(ok=True, equipment=equip.to_dict())


@bp.post("/<int:equip_id>/retire")
@login_required
def retire_equipment(org_id: int, equip_id: int):
    db = g.db
    _, err = _manage_guard(db, org_id)
    if err:
        return err
    equip = _get_equip(db, org_id, equip_id)
    if equip is None:
        return jsonify(ok=False, error="设备不存在"), 404
    if equip.status == EQUIP_RETIRED:
        return jsonify(ok=False, error="设备已停用"), 409
    data = request.get_json(silent=True) or {}
    reason = str(data.get("reason", "")).strip()[:2000]
    if not reason:
        return jsonify(ok=False, error="停用必须填写原因"), 400
    before = equip.to_dict()
    if not verify_and_sign(db, user=g.user, password=str(data.get("password", "")),
                           record_type="equipment", record_id=equip.id,
                           meaning="设备停用"):
        return jsonify(ok=False, error="密码不正确，停用取消"), 400
    equip.status = EQUIP_RETIRED
    equip.retire_reason = reason
    equip.retired_at = utcnow()
    equip.version = (equip.version or 1) + 1
    write_audit(db, actor=g.user, action="equipment.retire", entity_type="equipment",
                entity_id=equip.id, org_id=org_id, before=before,
                after=equip.to_dict(), reason=reason)
    db.commit()
    return jsonify(ok=True, equipment=equip.to_dict(), signatures=_signatures(db, equip.id))


@bp.post("/<int:equip_id>/calibrations")
@login_required
def add_calibration(org_id: int, equip_id: int):
    db = g.db
    _, err = _read_guard(db, org_id)
    if err:
        return err
    if not can_use_org_data(db, g.user, org_id):
        return jsonify(ok=False, error="forbidden"), 403
    equip = _get_equip(db, org_id, equip_id)
    if equip is None:
        return jsonify(ok=False, error="设备不存在"), 404
    if equip.status == EQUIP_RETIRED:
        return jsonify(ok=False, error="已停用的设备不可登记校准/维护"), 409
    data = request.get_json(silent=True) or {}
    kind = str(data.get("kind", "校准")).strip()[:20] or "校准"
    if kind not in CAL_KINDS:
        return jsonify(ok=False, error="无效的记录类别"), 400
    result = str(data.get("result", "合格")).strip()[:20] or "合格"
    if result not in CAL_RESULTS:
        return jsonify(ok=False, error="无效的结果"), 400
    performed = _parse_dt(data.get("performedDate"))
    rec = CalibrationRecord(
        org_id=org_id, equipment_id=equip_id, kind=kind, result=result,
        performed_date=performed or utcnow(),
        due_date=_parse_dt(data.get("dueDate")),
        certificate_no=str(data.get("certificateNo", "")).strip()[:120],
        agency=str(data.get("agency", "")).strip()[:120],
        performer=str(data.get("performer", "")).strip()[:100],
        notes=str(data.get("notes", ""))[:_NOTES_MAXLEN],
        created_by=g.user.id,
    )
    before = equip.to_dict()
    db.add(rec)
    db.flush()
    if kind in ("校准", "期间核查"):
        equip.last_cal_date = rec.performed_date
        if rec.due_date:
            equip.next_cal_date = rec.due_date
    elif rec.due_date:
        equip.next_maint_date = rec.due_date
    write_audit(db, actor=g.user, action="equipment.calibrate", entity_type="equipment",
                entity_id=equip.id, org_id=org_id, before=before, after=equip.to_dict(),
                reason=f"{kind}：{result}（证书 {rec.certificate_no or '无'}）")
    db.commit()
    return jsonify(ok=True, calibration=rec.to_dict(), equipment=equip.to_dict()), 201


@bp.post("/<int:equip_id>/calibrations/<int:cal_id>/void")
@login_required
def void_calibration(org_id: int, equip_id: int, cal_id: int):
    db = g.db
    _, err = _manage_guard(db, org_id)
    if err:
        return err
    rec = db.get(CalibrationRecord, cal_id)
    if rec is None or rec.is_deleted or rec.equipment_id != equip_id or rec.org_id != org_id:
        return jsonify(ok=False, error="校准记录不存在"), 404
    if rec.void_reason:
        return jsonify(ok=False, error="记录已作废"), 409
    data = request.get_json(silent=True) or {}
    reason = str(data.get("reason", "")).strip()[:2000]
    if not reason:
        return jsonify(ok=False, error="作废必须填写原因"), 400
    if not verify_and_sign(db, user=g.user, password=str(data.get("password", "")),
                           record_type="equipment", record_id=equip_id,
                           meaning="校准记录作废"):
        return jsonify(ok=False, error="密码不正确，作废取消"), 400
    rec.void_reason = reason
    write_audit(db, actor=g.user, action="equipment.calibrate.void", entity_type="equipment",
                entity_id=equip_id, org_id=org_id, before=rec.to_dict(),
                after={**rec.to_dict(), "voidReason": reason}, reason=reason)
    db.commit()
    return jsonify(ok=True, calibration=rec.to_dict())


@bp.get("/<int:equip_id>/audit")
@login_required
def equipment_audit(org_id: int, equip_id: int):
    db = g.db
    org = _active_org(db, org_id)
    if org is None:
        return jsonify(ok=False, error="组织不存在"), 404
    if not _can_audit(db, org_id):
        return jsonify(ok=False, error="forbidden"), 403
    equip = _get_equip(db, org_id, equip_id)
    if equip is None:
        return jsonify(ok=False, error="设备不存在"), 404
    rows = db.execute(
        select(AuditLog).where(
            AuditLog.entity_type == "equipment",
            AuditLog.entity_id == str(equip_id),
        ).order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
    ).scalars().all()
    return jsonify(ok=True, entries=[r.to_dict() for r in rows],
                   signatures=_signatures(db, equip_id))
