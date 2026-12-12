"""Org-scoped inventory routes (migrated from the old localStorage ledger).

Read access: any org member (including QA, read-only).
Write access: org_admin / sd / member (QA is read-only by design — GLP segregation).
Every change bumps `version` and writes an AuditLog entry with before/after snapshots.
"""
from __future__ import annotations

from flask import Blueprint, g, jsonify, request
from sqlalchemy import select

from audit import write_audit, verify_and_sign
from models import InventoryItem, Organization, PrepRecord, User, utcnow, PREP_MANAGE_ROLES, ROLE_ORG_ADMIN, ROLE_QA, ROLE_SD
from security import login_required, org_role, can_use_org_data

bp = Blueprint("inventory", __name__, url_prefix="/api/orgs/<int:org_id>/inventory")

_MAXLEN = {
    "name": 200, "category": 40, "spec": 120, "qty": 40, "unit": 40,
    "location": 120, "expiry": 32, "low": 40, "vendor": 160, "batch": 120,
    "received": 32, "opened": 32, "storage": 120,
}


def _active_org(db, org_id: int) -> Organization | None:
    org = db.get(Organization, org_id)
    return None if (org is None or org.is_deleted) else org


def _clean_fields(data: dict) -> dict:
    out = {}
    for f in InventoryItem.FIELDS:
        if f in data:
            v = data[f]
            s = "" if v is None else str(v)
            if f != "note":
                s = s.strip()[: _MAXLEN.get(f, 255)]
            out[f] = s
    return out


def _read_guard(db, org_id: int):
    """Return (org, error_response). Member-or-above may read."""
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


@bp.get("")
@login_required
def list_items(org_id: int):
    db = g.db
    _, err = _read_guard(db, org_id)
    if err:
        return err
    rows = db.execute(
        select(InventoryItem).where(InventoryItem.org_id == org_id,
                                    InventoryItem.deleted_at.is_(None))
        .order_by(InventoryItem.created_at.desc(), InventoryItem.id.desc())
    ).scalars().all()
    return jsonify(ok=True, items=[r.to_dict() for r in rows],
                   canWrite=can_use_org_data(db, g.user, org_id))


@bp.post("")
@login_required
def create_item(org_id: int):
    db = g.db
    _, err = _write_guard(db, org_id)
    if err:
        return err
    data = request.get_json(silent=True) or {}
    fields = _clean_fields(data)
    if not fields.get("name"):
        return jsonify(ok=False, error="名称不能为空"), 400
    item = InventoryItem(org_id=org_id, created_by=g.user.id, version=1, **fields)
    db.add(item)
    db.flush()
    write_audit(db, actor=g.user, action="inventory.create", entity_type="inventory_item",
                entity_id=item.id, org_id=org_id, after=item.to_dict())
    db.commit()
    return jsonify(ok=True, item=item.to_dict()), 201


@bp.post("/bulk")
@login_required
def bulk_create(org_id: int):
    """Bulk import (one-time localStorage migration, or CSV/paste import)."""
    db = g.db
    _, err = _write_guard(db, org_id)
    if err:
        return err
    data = request.get_json(silent=True) or {}
    rows = data.get("items")
    if not isinstance(rows, list) or not rows:
        return jsonify(ok=False, error="没有可导入的数据"), 400
    created = []
    names = []
    for raw in rows[:5000]:
        if not isinstance(raw, dict):
            continue
        fields = _clean_fields(raw)
        if not fields.get("name"):
            continue
        item = InventoryItem(org_id=org_id, created_by=g.user.id, version=1, **fields)
        db.add(item)
        created.append(item)
        names.append(item.name)
    if not created:
        return jsonify(ok=False, error="没有有效数据行（每行需有名称）"), 400
    db.flush()
    write_audit(db, actor=g.user, action="inventory.bulk_import", entity_type="inventory_item",
                entity_id="", org_id=org_id,
                after={"count": len(created), "names": names[:200]})
    db.commit()
    return jsonify(ok=True, count=len(created), items=[c.to_dict() for c in created]), 201


@bp.patch("/<int:item_id>")
@login_required
def update_item(org_id: int, item_id: int):
    db = g.db
    _, err = _write_guard(db, org_id)
    if err:
        return err
    item = db.get(InventoryItem, item_id)
    if item is None or item.is_deleted or item.org_id != org_id:
        return jsonify(ok=False, error="条目不存在"), 404
    fields = _clean_fields(request.get_json(silent=True) or {})
    if not fields:
        return jsonify(ok=False, error="没有要更新的字段"), 400
    before = item.to_dict()
    for k, v in fields.items():
        setattr(item, k, v)
    item.version = (item.version or 1) + 1
    write_audit(db, actor=g.user, action="inventory.update", entity_type="inventory_item",
                entity_id=item.id, org_id=org_id, before=before, after=item.to_dict())
    db.commit()
    return jsonify(ok=True, item=item.to_dict())


@bp.delete("/<int:item_id>")
@login_required
def delete_item(org_id: int, item_id: int):
    db = g.db
    _, err = _write_guard(db, org_id)
    if err:
        return err
    item = db.get(InventoryItem, item_id)
    if item is None or item.is_deleted or item.org_id != org_id:
        return jsonify(ok=False, error="条目不存在"), 404
    reason = str((request.get_json(silent=True) or {}).get("reason", "")).strip()
    before = item.to_dict()
    item.deleted_at = utcnow()
    write_audit(db, actor=g.user, action="inventory.delete", entity_type="inventory_item",
                entity_id=item.id, org_id=org_id, before=before, reason=reason)
    db.commit()
    return jsonify(ok=True)


@bp.post("/bulk-update")
@login_required
def bulk_update(org_id: int):
    db = g.db
    _, err = _write_guard(db, org_id)
    if err:
        return err
    data = request.get_json(silent=True) or {}
    ids = data.get("ids") or []
    patch = _clean_fields(data.get("patch") or {})
    if not ids or not patch:
        return jsonify(ok=False, error="缺少 ids 或 patch"), 400
    updated = 0
    for item in db.execute(select(InventoryItem).where(
            InventoryItem.org_id == org_id, InventoryItem.id.in_(ids),
            InventoryItem.deleted_at.is_(None))).scalars().all():
        before = item.to_dict()
        for k, v in patch.items():
            setattr(item, k, v)
        item.version = (item.version or 1) + 1
        write_audit(db, actor=g.user, action="inventory.bulk_update", entity_type="inventory_item",
                    entity_id=item.id, org_id=org_id, before=before, after=item.to_dict())
        updated += 1
    db.commit()
    return jsonify(ok=True, count=updated)


@bp.post("/bulk-delete")
@login_required
def bulk_delete(org_id: int):
    db = g.db
    _, err = _write_guard(db, org_id)
    if err:
        return err
    data = request.get_json(silent=True) or {}
    ids = data.get("ids") or []
    reason = str(data.get("reason", "")).strip()
    if not ids:
        return jsonify(ok=False, error="缺少 ids"), 400
    now = utcnow()
    deleted = 0
    for item in db.execute(select(InventoryItem).where(
            InventoryItem.org_id == org_id, InventoryItem.id.in_(ids),
            InventoryItem.deleted_at.is_(None))).scalars().all():
        before = item.to_dict()
        item.deleted_at = now
        write_audit(db, actor=g.user, action="inventory.bulk_delete", entity_type="inventory_item",
                    entity_id=item.id, org_id=org_id, before=before, reason=reason)
        deleted += 1
    db.commit()
    return jsonify(ok=True, count=deleted)


def _user_name(db, user_id) -> str:
    if not user_id:
        return ""
    u = db.get(User, user_id)
    return (u.display_name or u.username) if u else ""


@bp.get("/preps")
@login_required
def list_preps(org_id: int):
    db = g.db
    _, err = _read_guard(db, org_id)
    if err:
        return err
    rows = db.execute(
        select(PrepRecord).where(PrepRecord.org_id == org_id,
                                 PrepRecord.deleted_at.is_(None))
        .order_by(PrepRecord.created_at.desc(), PrepRecord.id.desc())
    ).scalars().all()
    items = []
    for r in rows:
        d = r.to_dict()
        d["createdByName"] = _user_name(db, r.created_by)
        d["voided"] = bool(r.void_reason)
        it = db.get(InventoryItem, r.item_id) if r.item_id else None
        d["itemName"] = it.name if it else ""
        d["itemBatch"] = it.batch if it else ""
        items.append(d)
    return jsonify(ok=True, items=items,
                   canManage=org_role(db, g.user, org_id) in PREP_MANAGE_ROLES)


@bp.post("/<int:item_id>/preps")
@login_required
def add_prep(org_id: int, item_id: int):
    db = g.db
    _, err = _write_guard(db, org_id)
    if err:
        return err
    item = db.get(InventoryItem, item_id)
    if item is None or item.is_deleted or item.org_id != org_id:
        return jsonify(ok=False, error="库存条目不存在"), 404
    data = request.get_json(silent=True) or {}
    rec = PrepRecord(
        org_id=org_id, item_id=item_id,
        solution_name=str(data.get("solutionName", "")).strip()[:200] or item.name,
        batch_no=str(data.get("batchNo", "")).strip()[:120] or item.batch,
        prep_date=str(data.get("prepDate", "")).strip()[:32],
        expiry_date=str(data.get("expiryDate", "")).strip()[:32],
        concentration=str(data.get("concentration", "")).strip()[:80],
        method=str(data.get("method", ""))[:20000],
        created_by=g.user.id,
    )
    if not rec.solution_name:
        return jsonify(ok=False, error="溶液名称不能为空"), 400
    db.add(rec)
    db.flush()
    write_audit(db, actor=g.user, action="inventory.prep", entity_type="inventory_item",
                entity_id=item_id, org_id=org_id, after=rec.to_dict(),
                reason=f"配制 {rec.solution_name}（批号 {rec.batch_no or '无'}）")
    db.commit()
    return jsonify(ok=True, prep=rec.to_dict()), 201


@bp.post("/preps/<int:prep_id>/void")
@login_required
def void_prep(org_id: int, prep_id: int):
    db = g.db
    _, err = _write_guard(db, org_id)
    if err:
        return err
    if org_role(db, g.user, org_id) not in PREP_MANAGE_ROLES:
        return jsonify(ok=False, error="仅 SD / 组织管理员可作废配制记录"), 403
    rec = db.get(PrepRecord, prep_id)
    if rec is None or rec.is_deleted or rec.org_id != org_id:
        return jsonify(ok=False, error="配制记录不存在"), 404
    if rec.void_reason:
        return jsonify(ok=False, error="记录已作废"), 409
    data = request.get_json(silent=True) or {}
    reason = str(data.get("reason", "")).strip()[:2000]
    if not reason:
        return jsonify(ok=False, error="作废必须填写原因"), 400
    if not verify_and_sign(db, user=g.user, password=str(data.get("password", "")),
                           record_type="prep_record", record_id=rec.id,
                           meaning="配制记录作废"):
        return jsonify(ok=False, error="密码不正确，作废取消"), 400
    rec.void_reason = reason
    write_audit(db, actor=g.user, action="inventory.prep.void", entity_type="inventory_item",
                entity_id=rec.item_id or 0, org_id=org_id, before=rec.to_dict(),
                after={**rec.to_dict(), "voidReason": reason}, reason=reason)
    db.commit()
    return jsonify(ok=True, prep=rec.to_dict())
