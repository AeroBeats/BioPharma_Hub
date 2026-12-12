"""Org-scoped environmental monitoring (GLP 环境监控).

Areas define acceptance limits (temp °C / RH %) and the maximum gap between
readings. Readings are append-only, server-timestamped events; voiding
(reason + e-signature) is the correction path. The list endpoint derives each
area's latest reading, out-of-range flag and reading-overdue flag so the UI
can warn before a deviation goes unnoticed.
"""
from __future__ import annotations

import datetime as dt

from flask import Blueprint, g, jsonify, request
from sqlalchemy import select

from audit import write_audit, verify_and_sign
from models import (
    AuditLog, EnvArea, EnvReading, Organization, User, utcnow,
    ENV_MANAGE_ROLES, ROLE_ORG_ADMIN, ROLE_QA, ROLE_SD,
)
from security import login_required, org_role, can_use_org_data

bp = Blueprint("env", __name__, url_prefix="/api/orgs/<int:org_id>/env")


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
    if org_role(db, g.user, org_id) not in ENV_MANAGE_ROLES:
        return None, (jsonify(ok=False, error="仅 SD / 组织管理员可管理监控区域"), 403)
    return org, None


def _can_audit(db, org_id: int) -> bool:
    return org_role(db, g.user, org_id) in (ROLE_ORG_ADMIN, ROLE_QA, ROLE_SD)


def _user_name(db, user_id) -> str:
    if not user_id:
        return ""
    u = db.get(User, user_id)
    return (u.display_name or u.username) if u else ""


def _as_naive(d: dt.datetime) -> dt.datetime:
    return d.replace(tzinfo=None) if d.tzinfo else d


def _out_of_range(area: EnvArea, r: EnvReading) -> list:
    flags = []
    if r.temp is not None:
        if area.temp_min is not None and r.temp < area.temp_min:
            flags.append(f"温度低于下限 {area.temp_min}°C")
        if area.temp_max is not None and r.temp > area.temp_max:
            flags.append(f"温度高于上限 {area.temp_max}°C")
    if r.rh is not None:
        if area.rh_min is not None and r.rh < area.rh_min:
            flags.append(f"湿度低于下限 {area.rh_min}%")
        if area.rh_max is not None and r.rh > area.rh_max:
            flags.append(f"湿度高于上限 {area.rh_max}%")
    return flags


def _get_area(db, org_id: int, area_id: int) -> EnvArea | None:
    a = db.get(EnvArea, area_id)
    if a is None or a.is_deleted or a.org_id != org_id:
        return None
    return a


def _latest_reading(db, area_id: int) -> EnvReading | None:
    return db.execute(
        select(EnvReading).where(EnvReading.area_id == area_id,
                                 EnvReading.void_reason == "",
                                 EnvReading.deleted_at.is_(None))
        .order_by(EnvReading.recorded_at.desc(), EnvReading.id.desc()).limit(1)
    ).scalars().first()


@bp.get("")
@login_required
def list_env(org_id: int):
    db = g.db
    _, err = _read_guard(db, org_id)
    if err:
        return err
    areas = db.execute(
        select(EnvArea).where(EnvArea.org_id == org_id, EnvArea.deleted_at.is_(None))
        .order_by(EnvArea.id.asc())
    ).scalars().all()
    now = _as_naive(utcnow())
    items = []
    for a in areas:
        d = a.to_dict()
        last = _latest_reading(db, a.id)
        if last:
            d["lastReading"] = last.to_dict()
            d["lastByName"] = _user_name(db, last.created_by)
            d["outOfRange"] = _out_of_range(a, last)
            gap_h = (now - _as_naive(last.recorded_at)).total_seconds() / 3600
            d["readingOverdue"] = gap_h > (a.interval_hours or 24)
        else:
            d["lastReading"] = None
            d["outOfRange"] = []
            d["readingOverdue"] = True
        items.append(d)
    return jsonify(ok=True, items=items,
                   canManage=org_role(db, g.user, org_id) in ENV_MANAGE_ROLES,
                   canRecord=can_use_org_data(db, g.user, org_id),
                   canAudit=_can_audit(db, org_id))


@bp.post("/areas")
@login_required
def create_area(org_id: int):
    db = g.db
    _, err = _manage_guard(db, org_id)
    if err:
        return err
    data = request.get_json(silent=True) or {}
    name = str(data.get("name", "")).strip()[:120]
    if not name:
        return jsonify(ok=False, error="区域名称不能为空"), 400

    def _f(key):
        v = data.get(key)
        if v in (None, ""):
            return None
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    interval = data.get("intervalHours")
    try:
        interval = max(1, min(24 * 30, int(interval)))
    except (TypeError, ValueError):
        interval = 24
    area = EnvArea(
        org_id=org_id, name=name,
        temp_min=_f("tempMin"), temp_max=_f("tempMax"),
        rh_min=_f("rhMin"), rh_max=_f("rhMax"),
        interval_hours=interval,
        note=str(data.get("note", ""))[:2000],
        created_by=g.user.id,
    )
    db.add(area)
    db.flush()
    write_audit(db, actor=g.user, action="env.area.create", entity_type="env_area",
                entity_id=area.id, org_id=org_id, after=area.to_dict())
    db.commit()
    return jsonify(ok=True, area=area.to_dict()), 201


@bp.patch("/areas/<int:area_id>")
@login_required
def update_area(org_id: int, area_id: int):
    db = g.db
    _, err = _manage_guard(db, org_id)
    if err:
        return err
    area = _get_area(db, org_id, area_id)
    if area is None:
        return jsonify(ok=False, error="区域不存在"), 404
    data = request.get_json(silent=True) or {}
    before = area.to_dict()
    if "name" in data:
        name = str(data.get("name", "")).strip()[:120]
        if not name:
            return jsonify(ok=False, error="区域名称不能为空"), 400
        area.name = name
    for key, col in (("tempMin", "temp_min"), ("tempMax", "temp_max"),
                     ("rhMin", "rh_min"), ("rhMax", "rh_max")):
        if key in data:
            v = data.get(key)
            if v in (None, ""):
                setattr(area, col, None)
            else:
                try:
                    setattr(area, col, float(v))
                except (TypeError, ValueError):
                    return jsonify(ok=False, error=f"无效的{key}数值"), 400
    if "intervalHours" in data:
        try:
            area.interval_hours = max(1, min(24 * 30, int(data.get("intervalHours"))))
        except (TypeError, ValueError):
            return jsonify(ok=False, error="无效的监测间隔"), 400
    if "note" in data:
        area.note = str(data.get("note", ""))[:2000]
    write_audit(db, actor=g.user, action="env.area.update", entity_type="env_area",
                entity_id=area.id, org_id=org_id, before=before, after=area.to_dict())
    db.commit()
    return jsonify(ok=True, area=area.to_dict())


@bp.post("/areas/<int:area_id>/readings")
@login_required
def add_reading(org_id: int, area_id: int):
    db = g.db
    _, err = _read_guard(db, org_id)
    if err:
        return err
    if not can_use_org_data(db, g.user, org_id):
        return jsonify(ok=False, error="forbidden"), 403
    area = _get_area(db, org_id, area_id)
    if area is None:
        return jsonify(ok=False, error="区域不存在"), 404
    data = request.get_json(silent=True) or {}

    def _f(key):
        v = data.get(key)
        if v in (None, ""):
            return None
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    temp, rh = _f("temp"), _f("rh")
    if temp is None and rh is None:
        return jsonify(ok=False, error="温度与湿度至少填一项"), 400
    rec = EnvReading(
        org_id=org_id, area_id=area_id, temp=temp, rh=rh,
        recorded_at=utcnow(),
        note=str(data.get("note", "")).strip()[:500],
        created_by=g.user.id,
    )
    db.add(rec)
    db.flush()
    flags = _out_of_range(area, rec)
    write_audit(db, actor=g.user, action="env.reading", entity_type="env_area",
                entity_id=area_id, org_id=org_id, after=rec.to_dict(),
                reason=("；".join(flags) or None))
    db.commit()
    return jsonify(ok=True, reading=rec.to_dict(), outOfRange=flags), 201


@bp.post("/readings/<int:reading_id>/void")
@login_required
def void_reading(org_id: int, reading_id: int):
    db = g.db
    _, err = _manage_guard(db, org_id)
    if err:
        return err
    rec = db.get(EnvReading, reading_id)
    if rec is None or rec.is_deleted or rec.org_id != org_id:
        return jsonify(ok=False, error="记录不存在"), 404
    if rec.void_reason:
        return jsonify(ok=False, error="记录已作废"), 409
    data = request.get_json(silent=True) or {}
    reason = str(data.get("reason", "")).strip()[:2000]
    if not reason:
        return jsonify(ok=False, error="作废必须填写原因"), 400
    if not verify_and_sign(db, user=g.user, password=str(data.get("password", "")),
                           record_type="env_reading", record_id=rec.id,
                           meaning="环境记录作废"):
        return jsonify(ok=False, error="密码不正确，作废取消"), 400
    rec.void_reason = reason
    write_audit(db, actor=g.user, action="env.reading.void", entity_type="env_area",
                entity_id=rec.area_id, org_id=org_id, before=rec.to_dict(),
                after={**rec.to_dict(), "voidReason": reason}, reason=reason)
    db.commit()
    return jsonify(ok=True, reading=rec.to_dict())


@bp.get("/areas/<int:area_id>/readings")
@login_required
def list_readings(org_id: int, area_id: int):
    db = g.db
    _, err = _read_guard(db, org_id)
    if err:
        return err
    area = _get_area(db, org_id, area_id)
    if area is None:
        return jsonify(ok=False, error="区域不存在"), 404
    rows = db.execute(
        select(EnvReading).where(EnvReading.area_id == area_id,
                                 EnvReading.deleted_at.is_(None))
        .order_by(EnvReading.recorded_at.desc(), EnvReading.id.desc()).limit(200)
    ).scalars().all()
    items = []
    for r in rows:
        d = r.to_dict()
        d["createdByName"] = _user_name(db, r.created_by)
        d["voided"] = bool(r.void_reason)
        d["outOfRange"] = [] if r.void_reason else _out_of_range(area, r)
        items.append(d)
    return jsonify(ok=True, items=items, area=area.to_dict())


@bp.get("/areas/<int:area_id>/audit")
@login_required
def env_audit(org_id: int, area_id: int):
    db = g.db
    org = _active_org(db, org_id)
    if org is None:
        return jsonify(ok=False, error="组织不存在"), 404
    if not _can_audit(db, org_id):
        return jsonify(ok=False, error="forbidden"), 403
    area = _get_area(db, org_id, area_id)
    if area is None:
        return jsonify(ok=False, error="区域不存在"), 404
    rows = db.execute(
        select(AuditLog).where(
            AuditLog.entity_type == "env_area",
            AuditLog.entity_id == str(area_id),
        ).order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
    ).scalars().all()
    return jsonify(ok=True, entries=[r.to_dict() for r in rows])
