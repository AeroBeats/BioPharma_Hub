"""End-to-end backend smoke test (runs against a throwaway SQLite DB).

Usage:  python smoke_test.py            # standalone (exit code 1 on failure)
        pytest tests/test_smoke.py      # same flow, driven by pytest
Exercises the full GLP-aligned flow: auth, invite-code org creation, org-code join,
role permissions, org-scoped inventory CRUD/bulk, audit trail, e-signature gates,
and last-admin guards. Prints PASS/FAIL per check.
"""
from __future__ import annotations

import io
import os
import sys
import tempfile

# Fresh throwaway DB before importing the app.
_tmp = tempfile.mkdtemp(prefix="bph_smoke_")
os.environ["DB_BACKEND"] = "sqlite"
os.environ["SQLITE_PATH"] = os.path.join(_tmp, "smoke.db")
os.environ["JWT_SECRET"] = "smoke-test-secret-0123456789abcdef"  # >=32B: avoids HMAC length warnings
os.environ["ALLOWED_ORIGINS"] = "http://localhost"
os.environ["RAW_DATA_DIR"] = os.path.join(_tmp, "raw")
os.environ["RAW_DATA_MAX_MB"] = "1"
# Pre-set empty so dotenv never injects the real key: smoke runs must stay offline.
os.environ["DEEPSEEK_API_KEY"] = ""

from app import app  # noqa: E402
from db import init_db, SessionLocal  # noqa: E402
from models import User  # noqa: E402
from security import hash_password  # noqa: E402

FAILURES = []


def check(name: str, cond: bool, extra=""):
    status = "PASS" if cond else "FAIL"
    if not cond:
        FAILURES.append(name)
    print(f"[{status}] {name}" + (f"  -> {extra}" if extra and not cond else ""))


def bootstrap_super_admin(username="root", password="rootpass123"):
    init_db()
    db = SessionLocal()
    try:
        u = User(username=username, password_hash=hash_password(password),
                 display_name="Root", is_super_admin=True)
        db.add(u)
        db.commit()
    finally:
        db.close()


client = app.test_client()


def call(method, path, token=None, json=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    fn = getattr(client, method)
    return fn(path, headers=headers, json=json)


def call_files(method, path, token=None, data=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    fn = getattr(client, method)
    return fn(path, headers=headers, data=data, content_type="multipart/form-data")


def body(resp):
    try:
        return resp.get_json()
    except Exception:
        return {}


def run_checks() -> list[str]:
    """Run the whole end-to-end flow; return the names of failed checks.

    Returns an empty list when every assertion passes. Kept importable so the
    pytest suite (tests/test_smoke.py) drives the exact same sequence.
    """
    bootstrap_super_admin()

    # health
    r = call("get", "/health")
    check("health ok", r.status_code == 200 and body(r).get("ok") is True)

    # register two normal users
    r = call("post", "/api/auth/register", json={"username": "alice", "password": "alicepass1", "displayName": "Alice"})
    check("register alice", r.status_code == 201 and body(r).get("token"), str(body(r)))
    alice = body(r).get("token")
    r = call("post", "/api/auth/register", json={"username": "bob", "password": "bobpass123"})
    check("register bob", r.status_code == 201 and body(r).get("token"))
    bob = body(r).get("token")

    # duplicate + weak password
    r = call("post", "/api/auth/register", json={"username": "alice", "password": "anotherpass1"})
    check("duplicate username rejected", r.status_code == 409)
    r = call("post", "/api/auth/register", json={"username": "carol", "password": "short"})
    check("weak password rejected", r.status_code == 400)

    # login
    r = call("post", "/api/auth/login", json={"username": "alice", "password": "wrong"})
    check("login wrong password rejected", r.status_code == 401)
    r = call("post", "/api/auth/login", json={"username": "root", "password": "rootpass123"})
    check("login root", r.status_code == 200 and body(r).get("token"))
    root = body(r).get("token")

    # me
    r = call("get", "/api/auth/me", token=alice)
    check("me returns alice", body(r).get("user", {}).get("username") == "alice")
    r = call("get", "/api/auth/me")
    check("me without token 401", r.status_code == 401)

    # non-admin cannot access admin
    r = call("get", "/api/admin/users", token=alice)
    check("admin endpoint forbidden for user", r.status_code == 403)

    # root generates an invite code
    r = call("post", "/api/admin/invite-codes", token=root, json={"note": "for alice", "maxUses": 1, "expiresInDays": 7})
    check("create invite code", r.status_code == 201 and body(r).get("code", {}).get("code"), str(body(r)))
    invite_code = body(r).get("code", {}).get("code")

    # alice creates an org with the invite code
    r = call("post", "/api/orgs", token=alice, json={"name": "分子生物学实验室", "inviteCode": invite_code, "description": "PCR/克隆"})
    check("create org via invite", r.status_code == 201 and body(r).get("org", {}).get("orgCode"), str(body(r)))
    org = body(r).get("org", {})
    org_id = org.get("id")
    org_code = org.get("orgCode")
    check("creator is org_admin", body(r).get("role") == "org_admin")

    # invite code consumed -> reuse fails (maxUses=1)
    r = call("post", "/api/orgs", token=bob, json={"name": "Another Org", "inviteCode": invite_code})
    check("used invite code rejected", r.status_code == 400, str(body(r)))

    # bad invite code
    r = call("post", "/api/orgs", token=bob, json={"name": "X Org", "inviteCode": "INV-NOPE"})
    check("invalid invite code rejected", r.status_code == 404)

    # bob joins via org code
    r = call("post", "/api/orgs/join", token=bob, json={"orgCode": org_code})
    check("bob joins via org code", r.status_code == 200 and body(r).get("role") == "member", str(body(r)))
    r = call("post", "/api/orgs/join", token=bob, json={"orgCode": org_code})
    check("duplicate join rejected", r.status_code == 409)

    # members list
    r = call("get", f"/api/orgs/{org_id}/members", token=alice)
    members = body(r).get("members", [])
    check("members list has 2", len(members) == 2, str(members))
    bob_id = next((m["userId"] for m in members if m["username"] == "bob"), None)

    # bob (member) cannot manage org
    r = call("patch", f"/api/orgs/{org_id}", token=bob, json={"name": "Hacked"})
    check("member cannot edit org", r.status_code == 403)

    # alice (org_admin) edits org
    r = call("patch", f"/api/orgs/{org_id}", token=alice, json={"name": "分子生物学实验室(改名)"})
    check("org_admin edits org", r.status_code == 200 and body(r).get("org", {}).get("name", "").endswith("(改名)"))

    # inventory: alice creates an item
    r = call("post", f"/api/orgs/{org_id}/inventory", token=alice,
             json={"name": "Taq DNA 聚合酶", "category": "酶", "qty": "100", "unit": "U", "vendor": "Takara", "batch": "B001", "expiry": "2027-01-01", "low": "20"})
    check("create inventory item", r.status_code == 201 and body(r).get("item", {}).get("id"), str(body(r)))
    item_id = body(r).get("item", {}).get("id")

    # bob (member) can read and write inventory
    r = call("get", f"/api/orgs/{org_id}/inventory", token=bob)
    check("member reads inventory", r.status_code == 200 and len(body(r).get("items", [])) == 1)
    check("member canWrite true", body(r).get("canWrite") is True)
    r = call("post", f"/api/orgs/{org_id}/inventory", token=bob, json={"name": "dNTP Mix", "category": "试剂", "qty": "5", "unit": "mM"})
    check("member creates item", r.status_code == 201)
    dntp_id = body(r).get("item", {}).get("id")

    # update bumps version + audit
    r = call("patch", f"/api/orgs/{org_id}/inventory/{item_id}", token=alice, json={"qty": "80"})
    check("update item version=2", body(r).get("item", {}).get("version") == 2, str(body(r)))

    # bulk import
    r = call("post", f"/api/orgs/{org_id}/inventory/bulk", token=alice,
             json={"items": [{"name": "枪头 200uL", "category": "耗材", "qty": "10", "unit": "盒"},
                             {"name": "无水乙醇", "category": "试剂", "qty": "500", "unit": "mL"},
                             {"name": "", "category": "试剂"}]})
    check("bulk import skips empty name", body(r).get("count") == 2, str(body(r)))

    # bulk update + delete
    r = call("post", f"/api/orgs/{org_id}/inventory/bulk-update", token=alice,
             json={"ids": [dntp_id], "patch": {"location": "-20℃ 冰箱"}})
    check("bulk update", body(r).get("count") == 1)
    r = call("post", f"/api/orgs/{org_id}/inventory/bulk-delete", token=alice, json={"ids": [dntp_id], "reason": "用完"})
    check("bulk delete", body(r).get("count") == 1)
    r = call("get", f"/api/orgs/{org_id}/inventory", token=alice)
    check("deleted item hidden", all(i["id"] != dntp_id for i in body(r).get("items", [])))

    # promote bob to QA -> read-only
    r = call("patch", f"/api/orgs/{org_id}/members/{bob_id}", token=alice, json={"role": "qa"})
    check("promote bob to qa", r.status_code == 200, str(body(r)))
    r = call("post", f"/api/orgs/{org_id}/inventory", token=bob, json={"name": "QA 不应能写"})
    check("qa cannot write inventory", r.status_code == 403)
    r = call("get", f"/api/orgs/{org_id}/inventory", token=bob)
    check("qa can read inventory", r.status_code == 200)
    r = call("get", f"/api/orgs/{org_id}/audit", token=bob)
    check("qa can read audit trail", r.status_code == 200 and len(body(r).get("entries", [])) > 0)

    # audit trail visible to org_admin and has inventory.update
    r = call("get", f"/api/orgs/{org_id}/audit", token=alice)
    actions = [e["action"] for e in body(r).get("entries", [])]
    check("audit has org.create", "org.create" in actions)
    check("audit has inventory.update", "inventory.update" in actions)
    check("audit has membership.update", "membership.update" in actions)

    # member cannot read audit (bob is qa now; demote to member and check)
    r = call("patch", f"/api/orgs/{org_id}/members/{bob_id}", token=alice, json={"role": "member"})
    check("demote bob to member", r.status_code == 200)
    r = call("get", f"/api/orgs/{org_id}/audit", token=bob)
    check("member cannot read audit", r.status_code == 403)

    # last-admin guard: alice is the only org_admin; demote self should fail
    r = call("patch", f"/api/orgs/{org_id}/members/{next(m['userId'] for m in members if m['username']=='alice')}",
             token=alice, json={"role": "member"})
    check("cannot demote last org_admin", r.status_code == 400, str(body(r)))

    # e-signature gate: root disables alice without password -> 400
    alice_id = next(m["userId"] for m in members if m["username"] == "alice")
    r = call("patch", f"/api/admin/users/{alice_id}", token=root, json={"disabled": True})
    check("disable without e-sign rejected", r.status_code == 400, str(body(r)))
    r = call("patch", f"/api/admin/users/{alice_id}", token=root, json={"disabled": True, "password": "rootpass123"})
    check("disable with e-sign ok", r.status_code == 200 and body(r).get("user", {}).get("disabled") is True)
    # disabled user token now invalid
    r = call("get", "/api/auth/me", token=alice)
    check("disabled user blocked", r.status_code == 401)
    # re-enable
    r = call("patch", f"/api/admin/users/{alice_id}", token=root, json={"disabled": False, "password": "rootpass123"})
    check("re-enable alice", r.status_code == 200)

    # admin overview
    r = call("get", "/api/admin/users", token=root)
    check("admin lists users", r.status_code == 200 and len(body(r).get("users", [])) >= 3)
    r = call("get", "/api/admin/orgs", token=root)
    check("admin lists orgs", r.status_code == 200 and len(body(r).get("orgs", [])) >= 1)
    r = call("get", "/api/admin/stats", token=root)
    check("admin stats", r.status_code == 200 and body(r).get("orgs", 0) >= 1)

    # ── Study reports (GLP) ──────────────────────────────────────────
    r = call("post", f"/api/orgs/{org_id}/reports", token=alice,
             json={"title": "化合物X 28天毒性试验报告", "study_type": "体内试验",
                   "objective": "评估亚慢性毒性", "results": "各剂量组未见明显异常", "conclusion": "在本试验条件下安全"})
    check("create report", r.status_code == 201 and body(r).get("report", {}).get("id"), str(body(r)))
    rpt = body(r).get("report", {})
    rpt_id = rpt.get("id")
    check("report_no format", str(rpt.get("reportNo", "")).startswith(f"RPT-{org_code}-")
          and str(rpt.get("reportNo", "")).endswith("-0001"), str(rpt.get("reportNo")))
    check("new report draft v1", rpt.get("status") == "draft" and rpt.get("version") == 1)

    # bob (member) can list + edit draft, cannot sign
    r = call("get", f"/api/orgs/{org_id}/reports", token=bob)
    check("member lists reports", r.status_code == 200 and len(body(r).get("items", [])) == 1)
    check("member canWrite not canSign", body(r).get("canWrite") is True and body(r).get("canSign") is False)
    r = call("patch", f"/api/orgs/{org_id}/reports/{rpt_id}", token=bob, json={"results": "各剂量组未见明显异常（复核）"})
    check("member edits draft version=2", body(r).get("report", {}).get("version") == 2, str(body(r)))
    r = call("post", f"/api/orgs/{org_id}/reports/{rpt_id}/finalize", token=bob, json={"password": "bobpass123"})
    check("member cannot finalize", r.status_code == 403)

    # ── Raw-data attachments (append-only) ────────────────────────────
    r = call_files("post", f"/api/orgs/{org_id}/reports/{rpt_id}/attachments", alice,
                   {"file": (io.BytesIO(b"well,conc,area\n1,10,2048\n"), "hplc-raw.csv")})
    check("upload attachment", r.status_code == 201 and len(body(r).get("attachment", {}).get("sha256", "")) == 64, str(body(r)))
    att_id = body(r).get("attachment", {}).get("id")
    r = call("get", f"/api/orgs/{org_id}/reports/{rpt_id}/attachments", token=bob)
    check("member lists attachments", r.status_code == 200 and len(body(r).get("attachments", [])) == 1)
    r = call("get", f"/api/orgs/{org_id}/reports/{rpt_id}/attachments/{att_id}/download", token=bob)
    check("download returns original bytes", r.status_code == 200 and r.data.startswith(b"well,conc,area"))
    r = call("get", f"/api/orgs/{org_id}/reports/{rpt_id}/attachments/{att_id}/download")
    check("download without token 401", r.status_code == 401)
    r = call_files("post", f"/api/orgs/{org_id}/reports/{rpt_id}/attachments", alice,
                   {"file": (io.BytesIO(b"MZ\x00\x01"), "payload.exe")})
    check("bad extension rejected", r.status_code == 400, str(body(r)))
    r = call_files("post", f"/api/orgs/{org_id}/reports/{rpt_id}/attachments", alice,
                   {"file": (io.BytesIO(b"x" * (1024 * 1024 + 100)), "big.csv")})
    check("oversize rejected (test limit 1MB)", r.status_code == 400, str(body(r)))

    # supersede = upload new version, old marked (append-only, never overwritten)
    r = call_files("post", f"/api/orgs/{org_id}/reports/{rpt_id}/attachments", bob,
                   {"file": (io.BytesIO(b"well,conc,area\n1,10,2048\n2,20,4096\n"), "hplc-raw-v2.csv"),
                    "replaces": str(att_id)})
    check("supersede upload", r.status_code == 201 and body(r).get("attachment", {}).get("replacesId") == att_id, str(body(r)))
    att2 = body(r).get("attachment", {})
    att2_id, att2_sha = att2.get("id"), att2.get("sha256")
    r = call("get", f"/api/orgs/{org_id}/reports/{rpt_id}/attachments", token=alice)
    atts = body(r).get("attachments", [])
    old_att = next((a for a in atts if a["id"] == att_id), {})
    check("old attachment marked superseded", old_att.get("superseded") is True and len(atts) == 2, str(atts))
    r = call_files("post", f"/api/orgs/{org_id}/reports/{rpt_id}/attachments", alice,
                   {"file": (io.BytesIO(b"x"), "x.csv"), "replaces": str(att_id)})
    check("cannot supersede an already superseded", r.status_code == 400)

    # remove = soft delete, reason required (file kept on disk per retention)
    r = call_files("post", f"/api/orgs/{org_id}/reports/{rpt_id}/attachments", alice,
                   {"file": (io.BytesIO(b"temp notes"), "temp-notes.txt")})
    att3_id = body(r).get("attachment", {}).get("id")
    r = call("delete", f"/api/orgs/{org_id}/reports/{rpt_id}/attachments/{att3_id}", token=alice, json={})
    check("delete attachment without reason rejected", r.status_code == 400)
    r = call("delete", f"/api/orgs/{org_id}/reports/{rpt_id}/attachments/{att3_id}", token=alice, json={"reason": "误传"})
    check("delete attachment ok", r.status_code == 200)
    r = call("get", f"/api/orgs/{org_id}/reports/{rpt_id}/attachments", token=alice)
    check("deleted attachment hidden", all(a["id"] != att3_id for a in body(r).get("attachments", [])))
    r = call("get", f"/api/orgs/{org_id}/reports/{rpt_id}/attachments/{att3_id}/download", token=alice)
    check("deleted attachment not downloadable", r.status_code == 404)

    # finalize gates: wrong password / empty results
    r = call("post", f"/api/orgs/{org_id}/reports/{rpt_id}/finalize", token=alice, json={"password": "wrongpass"})
    check("finalize wrong password rejected", r.status_code == 400)
    r = call("post", f"/api/orgs/{org_id}/reports", token=alice, json={"title": "空结果报告"})
    empty_id = body(r).get("report", {}).get("id")
    r = call("post", f"/api/orgs/{org_id}/reports/{empty_id}/finalize", token=alice, json={"password": "alicepass1"})
    check("finalize empty results rejected", r.status_code == 400)

    # alice (org_admin) finalizes with correct password -> e-signature recorded
    r = call("post", f"/api/orgs/{org_id}/reports/{rpt_id}/finalize", token=alice, json={"password": "alicepass1"})
    check("finalize ok", r.status_code == 200 and body(r).get("report", {}).get("status") == "finalized", str(body(r)))
    sigs = body(r).get("signatures", [])
    check("e-signature recorded", any(s["meaning"] == "报告定稿" and s["username"] == "alice" for s in sigs), str(sigs))
    check("finalize locks attachment manifest",
          att2_sha in [a.get("sha256") for a in body(r).get("attachments", [])], str(body(r).get("attachments")))

    # finalized report locked
    r = call("patch", f"/api/orgs/{org_id}/reports/{rpt_id}", token=alice, json={"title": "试图修改"})
    check("finalized report locked", r.status_code == 409)
    r = call_files("post", f"/api/orgs/{org_id}/reports/{rpt_id}/attachments", alice,
                   {"file": (io.BytesIO(b"late"), "late.csv")})
    check("finalized report attachments locked", r.status_code == 409)

    # QA read-only on reports
    r = call("patch", f"/api/orgs/{org_id}/members/{bob_id}", token=alice, json={"role": "qa"})
    check("promote bob to qa (reports)", r.status_code == 200)
    r = call("post", f"/api/orgs/{org_id}/reports", token=bob, json={"title": "QA 不应能建"})
    check("qa cannot create report", r.status_code == 403)
    r = call("get", f"/api/orgs/{org_id}/reports", token=bob)
    check("qa can read reports", r.status_code == 200 and body(r).get("canWrite") is False)
    r = call("get", f"/api/orgs/{org_id}/reports/{rpt_id}/attachments", token=bob)
    check("qa lists attachments read-only", r.status_code == 200 and body(r).get("canWrite") is False)
    r = call_files("post", f"/api/orgs/{org_id}/reports/{rpt_id}/attachments", bob,
                   {"file": (io.BytesIO(b"x"), "qa.csv")})
    check("qa cannot upload attachment", r.status_code == 403)
    r = call("get", f"/api/orgs/{org_id}/reports/{rpt_id}/attachments/{att2_id}/download", token=bob)
    check("qa can download attachment", r.status_code == 200)

    # audit trail: qa can read report audit; member cannot
    r = call("get", f"/api/orgs/{org_id}/reports/{rpt_id}/audit", token=bob)
    entries = body(r).get("entries", [])
    actions = [e["action"] for e in entries]
    check("report audit complete",
          all(a in actions for a in ("report.create", "report.update", "report.finalize",
                                     "attachment.upload", "attachment.delete")), str(actions))
    fin = next((e for e in entries if e["action"] == "report.finalize"), {})
    check("finalize audit snapshot contains attachment sha", att2_sha in fin.get("after", ""))
    r = call("patch", f"/api/orgs/{org_id}/members/{bob_id}", token=alice, json={"role": "member"})
    r = call("get", f"/api/orgs/{org_id}/reports/{rpt_id}/audit", token=bob)
    check("member cannot read report audit", r.status_code == 403)

    # void: reason required, e-signed, irreversible
    r = call("post", f"/api/orgs/{org_id}/reports/{rpt_id}/void", token=alice, json={"password": "alicepass1"})
    check("void without reason rejected", r.status_code == 400)
    r = call("post", f"/api/orgs/{org_id}/reports/{rpt_id}/void", token=alice, json={"reason": "数据有误", "password": "alicepass1"})
    check("void ok", r.status_code == 200 and body(r).get("report", {}).get("status") == "voided", str(body(r)))
    r = call("post", f"/api/orgs/{org_id}/reports/{rpt_id}/void", token=alice, json={"reason": "重复作废", "password": "alicepass1"})
    check("double void rejected", r.status_code == 409)

    # ── Study protocols & supervisor review (GLP) ─────────────────────
    r = call("post", f"/api/orgs/{org_id}/protocols", token=alice,
             json={"title": "化合物BPH-2026 28天经口毒性试验方案", "study_type": "体内试验",
                   "objective": "评估亚慢性毒性，确定NOAEL", "test_system": "SD大鼠40只，雌雄各半",
                   "materials": "受试物BPH-2026，纯度98.5%", "methods": "4个剂量组灌胃给药28天，每周称体重",
                   "schedule": "2026-12适应期，2027-01给药", "statistics": "方差分析，P<0.05"})
    check("create protocol", r.status_code == 201 and body(r).get("protocol", {}).get("id"), str(body(r)))
    prot = body(r).get("protocol", {})
    prot_id = prot.get("id")
    check("protocol_no format", str(prot.get("protocolNo", "")).startswith(f"PRO-{org_code}-")
          and str(prot.get("protocolNo", "")).endswith("-0001"), str(prot.get("protocolNo")))
    check("new protocol draft v1", prot.get("status") == "draft" and prot.get("version") == 1)

    r = call("post", f"/api/orgs/{org_id}/protocols/{prot_id}/submit", token=bob)
    check("non-author cannot submit", r.status_code == 403)
    r = call("post", f"/api/orgs/{org_id}/protocols/{prot_id}/submit", token=alice)
    check("submit protocol", r.status_code == 200 and body(r).get("protocol", {}).get("status") == "submitted", str(body(r)))
    r = call("patch", f"/api/orgs/{org_id}/protocols/{prot_id}", token=alice, json={"title": "改了再交"})
    check("submitted protocol locked", r.status_code == 409)
    r = call("post", f"/api/orgs/{org_id}/protocols/{prot_id}/review", token=alice, json={"decision": "approve", "password": "alicepass1"})
    check("author cannot review own protocol", r.status_code == 403)
    r = call("post", f"/api/orgs/{org_id}/protocols/{prot_id}/review", token=bob, json={"decision": "approve", "password": "bobpass123"})
    check("member cannot review", r.status_code == 403)

    # bob becomes SD -> supervisor review
    r = call("patch", f"/api/orgs/{org_id}/members/{bob_id}", token=alice, json={"role": "sd"})
    check("promote bob to sd", r.status_code == 200)
    r = call("post", f"/api/orgs/{org_id}/protocols/{prot_id}/review", token=bob, json={"decision": "reject"})
    check("reject without comment rejected", r.status_code == 400)
    r = call("post", f"/api/orgs/{org_id}/protocols/{prot_id}/review", token=bob, json={"decision": "reject", "comment": "剂量设置依据不足，请补充"})
    check("reject ok", r.status_code == 200 and body(r).get("protocol", {}).get("status") == "rejected"
          and "剂量" in body(r).get("protocol", {}).get("reviewComment", ""), str(body(r)))

    # author edits the rejected protocol and resubmits
    r = call("patch", f"/api/orgs/{org_id}/protocols/{prot_id}", token=alice,
             json={"methods": "4个剂量组(0/50/150/500 mg/kg)灌胃给药28天"})
    check("edit rejected protocol", r.status_code == 200 and body(r).get("protocol", {}).get("version", 0) >= 3, str(body(r)))
    r = call("post", f"/api/orgs/{org_id}/protocols/{prot_id}/submit", token=alice)
    check("resubmit ok", r.status_code == 200 and body(r).get("protocol", {}).get("status") == "submitted")

    # approve gate: wrong password, then correct password -> e-signature
    r = call("post", f"/api/orgs/{org_id}/protocols/{prot_id}/review", token=bob, json={"decision": "approve", "password": "wrongpass"})
    check("approve wrong password rejected", r.status_code == 400)
    r = call("post", f"/api/orgs/{org_id}/protocols/{prot_id}/review", token=bob, json={"decision": "approve", "comment": "同意开展", "password": "bobpass123"})
    check("approve ok", r.status_code == 200 and body(r).get("protocol", {}).get("status") == "approved", str(body(r)))
    check("approval e-signature recorded", any(s["meaning"] == "方案批准" and s["username"] == "bob" for s in body(r).get("signatures", [])), str(body(r).get("signatures")))
    r = call("patch", f"/api/orgs/{org_id}/protocols/{prot_id}", token=alice, json={"title": "试图修改"})
    check("approved protocol locked", r.status_code == 409)

    # one-click report from the approved protocol: shared sections copied verbatim
    r = call("post", f"/api/orgs/{org_id}/protocols/{prot_id}/to-report", token=alice, json={})
    check("to-report creates draft", r.status_code == 201 and body(r).get("report", {}).get("protocolId") == prot_id, str(body(r)))
    nr = body(r).get("report", {})
    check("to-report copies method sections", nr.get("objective", "").startswith("评估亚慢性毒性")
          and "500 mg/kg" in nr.get("methods", "")
          and nr.get("title") == "化合物BPH-2026 28天经口毒性试验方案", str(nr.get("methods")))
    r = call("get", f"/api/orgs/{org_id}/reports/{nr.get('id')}", token=alice)
    check("report detail shows protocolNo", str(body(r).get("report", {}).get("protocolNo", "")).startswith(f"PRO-{org_code}-"))
    r = call("post", f"/api/orgs/{org_id}/protocols/{prot_id}/to-report", token=bob)
    check("sd can also generate report", r.status_code == 201)

    # QA read + audit; member cannot audit
    r = call("patch", f"/api/orgs/{org_id}/members/{bob_id}", token=alice, json={"role": "qa"})
    check("demote bob to qa (protocols)", r.status_code == 200)
    r = call("get", f"/api/orgs/{org_id}/protocols", token=bob)
    check("qa can read protocols", r.status_code == 200 and body(r).get("canWrite") is False)
    r = call("post", f"/api/orgs/{org_id}/protocols/{prot_id}/to-report", token=bob)
    check("qa cannot generate report", r.status_code == 403)
    r = call("get", f"/api/orgs/{org_id}/protocols/{prot_id}/audit", token=bob)
    actions = [e["action"] for e in body(r).get("entries", [])]
    check("protocol audit complete", all(a in actions for a in ("protocol.create", "protocol.submit", "protocol.reject", "protocol.approve")), str(actions))
    r = call("patch", f"/api/orgs/{org_id}/members/{bob_id}", token=alice, json={"role": "member"})
    r = call("get", f"/api/orgs/{org_id}/protocols/{prot_id}/audit", token=bob)
    check("member cannot read protocol audit", r.status_code == 403)

    # void: reason + e-sign, irreversible
    r = call("post", f"/api/orgs/{org_id}/protocols/{prot_id}/void", token=alice, json={"reason": "试验取消"})
    check("void without password rejected", r.status_code == 400)
    r = call("post", f"/api/orgs/{org_id}/protocols/{prot_id}/void", token=alice, json={"reason": "试验取消", "password": "alicepass1"})
    check("void protocol ok", r.status_code == 200 and body(r).get("protocol", {}).get("status") == "voided")

    # ── Training & qualification records (GLP) ────────────────────────
    r = call("post", f"/api/orgs/{org_id}/training", token=bob,
             json={"topic": "SOP-001 动物给药操作", "traineeId": bob_id})
    check("member cannot create training", r.status_code == 403)
    r = call("post", f"/api/orgs/{org_id}/training", token=alice,
             json={"topic": "SOP-001 动物给药操作", "traineeId": 999999})
    check("training for non-member rejected", r.status_code == 400)
    r = call("post", f"/api/orgs/{org_id}/training", token=alice,
             json={"topic": "SOP-001 动物给药操作", "traineeId": bob_id,
                   "material_type": "SOP", "trainer_name": "Alice",
                   "protocolId": prot_id, "dueDate": "2027-06-30",
                   "content": "灌胃操作要点、剂量计算、动物福利"})
    check("create training record", r.status_code == 201 and body(r).get("record", {}).get("id"), str(body(r)))
    tr = body(r).get("record", {})
    tr_id = tr.get("id")
    check("training_no format", str(tr.get("trainingNo", "")).startswith(f"TR-{org_code}-"), str(tr.get("trainingNo")))
    check("new training assigned v1", tr.get("status") == "assigned" and tr.get("version") == 1)

    r = call("post", f"/api/orgs/{org_id}/training/{tr_id}/sign", token=alice, json={"password": "alicepass1"})
    check("non-trainee cannot sign", r.status_code == 403)
    r = call("post", f"/api/orgs/{org_id}/training/{tr_id}/sign", token=bob, json={"password": "wrongpass"})
    check("sign wrong password rejected", r.status_code == 400)
    r = call("post", f"/api/orgs/{org_id}/training/{tr_id}/sign", token=bob, json={"password": "bobpass123"})
    check("trainee signs ok", r.status_code == 200 and body(r).get("record", {}).get("status") == "signed", str(body(r)))
    check("sign e-signature recorded", any(s["meaning"] == "培训签收" and s["username"] == "bob" for s in body(r).get("signatures", [])), str(body(r).get("signatures")))
    r = call("patch", f"/api/orgs/{org_id}/training/{tr_id}", token=alice, json={"topic": "试图修改"})
    check("signed training locked", r.status_code == 409)

    # SD can assign; void requires reason + e-sign; audit role-gated
    r = call("patch", f"/api/orgs/{org_id}/members/{bob_id}", token=alice, json={"role": "sd"})
    check("promote bob to sd (training)", r.status_code == 200)
    r = call("post", f"/api/orgs/{org_id}/training", token=bob,
             json={"topic": "仪器操作：HPLC", "traineeId": alice_id, "material_type": "仪器操作"})
    check("sd can create training", r.status_code == 201)
    tr2_id = body(r).get("record", {}).get("id")
    r = call("post", f"/api/orgs/{org_id}/training/{tr2_id}/void", token=bob, json={"password": "bobpass123"})
    check("training void without reason rejected", r.status_code == 400)
    r = call("post", f"/api/orgs/{org_id}/training/{tr2_id}/void", token=bob, json={"reason": "指派错误", "password": "bobpass123"})
    check("training void ok", r.status_code == 200 and body(r).get("record", {}).get("status") == "voided")
    r = call("get", f"/api/orgs/{org_id}/training/{tr_id}/audit", token=bob)
    actions = [e["action"] for e in body(r).get("entries", [])]
    check("training audit complete", all(a in actions for a in ("training.create", "training.sign")), str(actions))
    r = call("patch", f"/api/orgs/{org_id}/members/{bob_id}", token=alice, json={"role": "member"})
    r = call("get", f"/api/orgs/{org_id}/training/{tr_id}/audit", token=bob)
    check("member cannot read training audit", r.status_code == 403)
    r = call("get", f"/api/orgs/{org_id}/training", token=bob)
    check("member can list training", r.status_code == 200 and body(r).get("canManage") is False)

    # ── Equipment ledger + calibration schedule (GLP) ─────────────────
    r = call("post", f"/api/orgs/{org_id}/equipment", token=bob, json={"name": "HPLC"})
    check("member cannot create equipment", r.status_code == 403)
    r = call("post", f"/api/orgs/{org_id}/equipment", token=alice,
             json={"name": "高效液相色谱仪", "model": "Agilent 1260", "manufacturer": "Agilent",
                   "serial_no": "CN12345", "location": "分析室", "custodian": "Alice",
                   "nextCalDate": "2026-01-01", "iqDate": "2025-06-01"})
    check("create equipment", r.status_code == 201 and body(r).get("equipment", {}).get("id"), str(body(r)))
    eq = body(r).get("equipment", {})
    eq_id = eq.get("id")
    check("equip_no format", str(eq.get("equipNo", "")).startswith(f"EQ-{org_code}-"), str(eq.get("equipNo")))
    r = call("get", f"/api/orgs/{org_id}/equipment", token=alice)
    item = next((e for e in body(r).get("items", []) if e["id"] == eq_id), {})
    check("cal overdue flagged", item.get("calOverdue") is True, str(item.get("nextCalDate")))
    r = call("patch", f"/api/orgs/{org_id}/equipment/{eq_id}", token=alice, json={"status": "maintenance"})
    check("status to maintenance", r.status_code == 200 and body(r).get("equipment", {}).get("status") == "maintenance")
    r = call("post", f"/api/orgs/{org_id}/equipment/{eq_id}/calibrations", token=bob,
             json={"kind": "校准", "result": "合格", "performedDate": "2026-12-01",
                   "dueDate": "2027-12-01", "certificateNo": "CAL-2026-001", "agency": "省计量院"})
    check("member can record calibration", r.status_code == 201, str(body(r)))
    check("calibration refreshes next date", body(r).get("equipment", {}).get("nextCalDate", "").startswith("2027-12-01"), str(body(r).get("equipment", {}).get("nextCalDate")))
    cal_id = body(r).get("calibration", {}).get("id")
    r = call("post", f"/api/orgs/{org_id}/equipment/{eq_id}/calibrations/{cal_id}/void", token=bob,
             json={"reason": "记错了", "password": "bobpass123"})
    check("member cannot void calibration", r.status_code == 403)
    r = call("post", f"/api/orgs/{org_id}/equipment/{eq_id}/calibrations/{cal_id}/void", token=alice,
             json={"password": "alicepass1"})
    check("void calibration without reason rejected", r.status_code == 400)
    r = call("post", f"/api/orgs/{org_id}/equipment/{eq_id}/calibrations/{cal_id}/void", token=alice,
             json={"reason": "证书编号录入错误", "password": "alicepass1"})
    check("void calibration ok", r.status_code == 200 and body(r).get("calibration", {}).get("voidReason") == "证书编号录入错误")
    r = call("post", f"/api/orgs/{org_id}/equipment/{eq_id}/calibrations/{cal_id}/void", token=alice,
             json={"reason": "重复", "password": "alicepass1"})
    check("double void calibration rejected", r.status_code == 409)
    r = call("post", f"/api/orgs/{org_id}/equipment/{eq_id}/retire", token=alice, json={"password": "alicepass1"})
    check("retire without reason rejected", r.status_code == 400)
    r = call("post", f"/api/orgs/{org_id}/equipment/{eq_id}/retire", token=alice, json={"reason": "报废", "password": "wrongpass"})
    check("retire wrong password rejected", r.status_code == 400)
    r = call("post", f"/api/orgs/{org_id}/equipment/{eq_id}/retire", token=alice, json={"reason": "超期服役报废", "password": "alicepass1"})
    check("retire ok", r.status_code == 200 and body(r).get("equipment", {}).get("status") == "retired")
    check("retire e-signature recorded", any(s["meaning"] == "设备停用" for s in body(r).get("signatures", [])), str(body(r).get("signatures")))
    r = call("patch", f"/api/orgs/{org_id}/equipment/{eq_id}", token=alice, json={"name": "改"})
    check("retired equipment locked", r.status_code == 409)
    r = call("post", f"/api/orgs/{org_id}/equipment/{eq_id}/calibrations", token=alice, json={})
    check("retired equipment cannot calibrate", r.status_code == 409)
    r = call("get", f"/api/orgs/{org_id}/equipment/{eq_id}/audit", token=bob)
    check("member cannot read equipment audit", r.status_code == 403)
    r = call("patch", f"/api/orgs/{org_id}/members/{bob_id}", token=alice, json={"role": "qa"})
    r = call("get", f"/api/orgs/{org_id}/equipment/{eq_id}/audit", token=bob)
    actions = [e["action"] for e in body(r).get("entries", [])]
    check("equipment audit complete", all(a in actions for a in ("equipment.create", "equipment.update", "equipment.calibrate", "equipment.retire")), str(actions))
    r = call("patch", f"/api/orgs/{org_id}/members/{bob_id}", token=alice, json={"role": "member"})

    # ── Reagent compliance: received/opened/storage + prep records ────
    r = call("post", f"/api/orgs/{org_id}/inventory", token=alice,
             json={"name": "甲醇（色谱级）", "category": "试剂", "batch": "LOT2026A",
                   "expiry": "2027-12-31", "received": "2026-11-01",
                   "opened": "2026-12-01", "storage": "阴凉柜 2-8°C 避光"})
    check("create reagent with compliance fields", r.status_code in (200, 201), str(body(r)))
    inv = body(r).get("item") or body(r).get("inventory") or {}
    inv_id = inv.get("id")
    check("reagent compliance fields round-trip", inv.get("received") == "2026-11-01"
          and inv.get("opened") == "2026-12-01" and inv.get("storage").startswith("阴凉柜"), str(inv))
    r = call("post", f"/api/orgs/{org_id}/inventory/{inv_id}/preps", token=bob,
             json={"solutionName": "50% 甲醇水溶液", "concentration": "50%",
                   "prepDate": "2026-12-10", "expiryDate": "2027-01-10", "method": "量取甲醇 500 mL 定容至 1 L"})
    check("member can record prep", r.status_code == 201, str(body(r)))
    prep_id = body(r).get("prep", {}).get("id")
    r = call("post", f"/api/orgs/{org_id}/inventory/preps/{prep_id}/void", token=bob,
             json={"reason": "记错", "password": "bobpass123"})
    check("member cannot void prep", r.status_code == 403)
    r = call("post", f"/api/orgs/{org_id}/inventory/preps/{prep_id}/void", token=alice,
             json={"password": "alicepass1"})
    check("void prep without reason rejected", r.status_code == 400)
    r = call("post", f"/api/orgs/{org_id}/inventory/preps/{prep_id}/void", token=alice,
             json={"reason": "浓度计算错误", "password": "alicepass1"})
    check("void prep ok", r.status_code == 200 and body(r).get("prep", {}).get("voidReason") == "浓度计算错误")

    # ── Environmental monitoring ──────────────────────────────────────
    r = call("post", f"/api/orgs/{org_id}/env/areas", token=bob, json={"name": "动物房"})
    check("member cannot create env area", r.status_code == 403)
    r = call("post", f"/api/orgs/{org_id}/env/areas", token=alice,
             json={"name": "动物房", "tempMin": 20, "tempMax": 26, "rhMin": 40, "rhMax": 70, "intervalHours": 12})
    check("create env area", r.status_code == 201, str(body(r)))
    area_id = body(r).get("area", {}).get("id")
    r = call("post", f"/api/orgs/{org_id}/env/areas/{area_id}/readings", token=bob, json={"temp": 30.5, "rh": 55})
    check("out-of-range reading flagged", r.status_code == 201 and len(body(r).get("outOfRange", [])) == 1, str(body(r)))
    rd_id = body(r).get("reading", {}).get("id")
    r = call("get", f"/api/orgs/{org_id}/env", token=alice)
    area = next((a for a in body(r).get("items", []) if a["id"] == area_id), {})
    check("area shows out-of-range latest", area.get("outOfRange") and area.get("readingOverdue") is False, str(area))
    r = call("post", f"/api/orgs/{org_id}/env/readings/{rd_id}/void", token=alice, json={"password": "alicepass1"})
    check("void reading without reason rejected", r.status_code == 400)
    r = call("post", f"/api/orgs/{org_id}/env/readings/{rd_id}/void", token=alice,
             json={"reason": "探头故障误报", "password": "alicepass1"})
    check("void reading ok", r.status_code == 200)
    r = call("get", f"/api/orgs/{org_id}/env", token=alice)
    area = next((a for a in body(r).get("items", []) if a["id"] == area_id), {})
    check("voided reading no longer counts", area.get("lastReading") is None and area.get("readingOverdue") is True, str(area))
    r = call("get", f"/api/orgs/{org_id}/env/areas/{area_id}/audit", token=bob)
    check("member cannot read env audit", r.status_code == 403)

    # ── Study entity + traceability chain ─────────────────────────────
    r = call("post", f"/api/orgs/{org_id}/studies", token=bob, json={"title": "x"})
    check("member cannot create study", r.status_code == 403)
    r = call("post", f"/api/orgs/{org_id}/studies", token=alice,
             json={"title": "BPH-2026 28 天毒性试验", "protocolId": prot_id, "sdId": alice_id,
                   "startDate": "2026-12-15"})
    check("create study with protocol", r.status_code == 201, str(body(r)))
    st = body(r).get("study", {})
    st_id = st.get("id")
    check("study_no format", str(st.get("studyNo", "")).startswith(f"ST-{org_code}-"), str(st.get("studyNo")))
    r = call("get", f"/api/orgs/{org_id}/studies/{st_id}", token=alice)
    check("protocol auto-linked", any(l["linkType"] == "protocol" and prot_id == l["refId"] for l in body(r).get("links", [])), str(body(r).get("links")))
    r = call("post", f"/api/orgs/{org_id}/studies/{st_id}/links", token=alice,
             json={"linkType": "operator", "refId": bob_id})
    check("link operator", r.status_code == 201 and "bob" in body(r).get("link", {}).get("snapshot", ""), str(body(r)))
    r = call("post", f"/api/orgs/{org_id}/studies/{st_id}/links", token=alice,
             json={"linkType": "reagent", "refId": inv_id})
    check("link reagent lot snapshot", r.status_code == 201 and "LOT2026A" in body(r).get("link", {}).get("snapshot", ""), str(body(r)))
    r = call("post", f"/api/orgs/{org_id}/studies/{st_id}/links", token=alice,
             json={"linkType": "equipment", "refId": eq_id})
    check("link equipment", r.status_code == 201 and body(r).get("link", {}).get("snapshot", "").startswith("EQ-"), str(body(r)))
    r = call("post", f"/api/orgs/{org_id}/studies/{st_id}/links", token=alice,
             json={"linkType": "report", "refId": rpt_id})
    check("link report", r.status_code == 201)
    r = call("get", f"/api/orgs/{org_id}/studies/{st_id}/trace", token=alice)
    trc = body(r)
    op = next((o for o in trc.get("operators", []) if o["userId"] == bob_id), {})
    check("operator qualification from signed training", op.get("qualifiedForProtocol") is True, str(op))
    rep = next((x for x in trc.get("reports", []) if x["reportId"] == rpt_id), {})
    check("trace includes raw-data attachments", isinstance(rep.get("attachments"), list), str(rep))
    r = call("patch", f"/api/orgs/{org_id}/studies/{st_id}", token=alice, json={"status": "ongoing"})
    check("study status transition", r.status_code == 200 and body(r).get("study", {}).get("status") == "ongoing")
    r = call("get", f"/api/orgs/{org_id}/studies/{st_id}/audit", token=bob)
    check("member cannot read study audit", r.status_code == 403)

    # ── QA workflow: plans, deviation/CAPA cases, signed closure ──────
    r = call("post", f"/api/orgs/{org_id}/qa/plans", token=bob, json={"title": "x"})
    check("member cannot create audit plan", r.status_code == 403)
    r = call("post", f"/api/orgs/{org_id}/qa/plans", token=alice,
             json={"title": "2026 年度 GLP 内部审计", "scope": "全设施", "plannedDate": "2026-12-20"})
    check("create audit plan", r.status_code == 201 and body(r).get("plan", {}).get("planNo", "").startswith(f"QAP-{org_code}-"), str(body(r)))
    plan_id = body(r).get("plan", {}).get("id")
    r = call("post", f"/api/orgs/{org_id}/qa/cases", token=bob,
             json={"kind": "bad-kind", "title": "无效类型"})
    check("case with invalid kind rejected", r.status_code == 400)
    r = call("post", f"/api/orgs/{org_id}/qa/cases", token=bob,
             json={"kind": "deviation", "title": "动物房温度超限偏差", "description": "12-10 温度 30.5°C 超上限",
                   "severity": "major", "entityType": "env", "entityRef": "动物房", "planId": plan_id})
    check("member raises deviation case", r.status_code == 201 and body(r).get("case", {}).get("caseNo", "").startswith(f"QA-{org_code}-"), str(body(r)))
    case_id = body(r).get("case", {}).get("id")
    r = call("post", f"/api/orgs/{org_id}/qa/cases/{case_id}/transition", token=bob,
             json={"status": "reviewing"})
    check("skip transition rejected", r.status_code == 400)
    r = call("post", f"/api/orgs/{org_id}/qa/cases/{case_id}/transition", token=bob,
             json={"status": "investigating"})
    check("member cannot advance case", r.status_code == 403)
    r = call("post", f"/api/orgs/{org_id}/qa/cases/{case_id}/transition", token=alice,
             json={"status": "investigating", "note": "空调机组故障，已报修"})
    check("advance to investigating sets investigation", r.status_code == 200
          and body(r).get("case", {}).get("investigation") == "空调机组故障，已报修", str(body(r)))
    r = call("post", f"/api/orgs/{org_id}/qa/cases/{case_id}/transition", token=alice,
             json={"status": "reviewing", "note": "更换压缩机并复测三天合格"})
    check("advance to reviewing sets corrective action", r.status_code == 200
          and body(r).get("case", {}).get("correctiveAction") == "更换压缩机并复测三天合格", str(body(r)))
    r = call("post", f"/api/orgs/{org_id}/qa/cases/{case_id}/transition", token=bob,
             json={"status": "closed", "reason": "r", "password": "bobpass123"})
    check("member cannot close case", r.status_code == 403)
    r = call("post", f"/api/orgs/{org_id}/qa/cases/{case_id}/transition", token=alice,
             json={"status": "closed", "password": "alicepass1"})
    check("close without reason rejected", r.status_code == 400)
    r = call("post", f"/api/orgs/{org_id}/qa/cases/{case_id}/transition", token=alice,
             json={"status": "closed", "reason": "CAPA 有效性确认，关闭", "password": "wrongpass"})
    check("close with bad password rejected", r.status_code == 400)
    r = call("post", f"/api/orgs/{org_id}/qa/cases/{case_id}/transition", token=alice,
             json={"status": "closed", "reason": "CAPA 有效性确认，关闭", "password": "alicepass1"})
    cc = body(r).get("case", {})
    check("close case with e-sign", r.status_code == 200 and cc.get("status") == "closed" and cc.get("closedAt"), str(body(r)))
    r = call("patch", f"/api/orgs/{org_id}/qa/cases/{case_id}", token=alice, json={"title": "改标题"})
    check("closed case read-only", r.status_code == 409)
    r = call("get", f"/api/orgs/{org_id}/qa", token=alice)
    plan_row = next((p for p in body(r).get("plans", []) if p["id"] == plan_id), {})
    check("plan shows finding count", plan_row.get("findingCount") == 1, str(plan_row))
    r = call("get", f"/api/orgs/{org_id}/qa/cases/{case_id}/audit", token=bob)
    check("member cannot read qa audit", r.status_code == 403)
    r = call("get", f"/api/orgs/{org_id}/qa/cases/{case_id}/audit", token=alice)
    check("qa audit has close entry", r.status_code == 200
          and any(e.get("action") == "qa.case.close" for e in body(r).get("entries", [])), str(body(r)))

    # ── Retention policies + study archiving ──────────────────────────
    r = call("post", f"/api/orgs/{org_id}/retention/policies", token=bob,
             json={"recordType": "study", "retentionYears": 10})
    check("member cannot create retention policy", r.status_code == 403)
    r = call("post", f"/api/orgs/{org_id}/retention/policies", token=alice,
             json={"recordType": "study", "retentionYears": 10, "note": "GLP 十年保留"})
    check("create retention policy", r.status_code == 201, str(body(r)))
    r = call("post", f"/api/orgs/{org_id}/retention/policies", token=alice,
             json={"recordType": "study", "retentionYears": 5})
    check("duplicate policy rejected", r.status_code == 409)
    r = call("post", f"/api/orgs/{org_id}/retention/studies/{st_id}/archive", token=alice,
             json={"reason": "结题归档", "password": "alicepass1"})
    check("archive ongoing study rejected", r.status_code == 400)
    r = call("patch", f"/api/orgs/{org_id}/studies/{st_id}", token=alice, json={"status": "completed"})
    check("complete study", r.status_code == 200)
    r = call("post", f"/api/orgs/{org_id}/retention/studies/{st_id}/archive", token=alice,
             json={"password": "alicepass1"})
    check("archive without reason rejected", r.status_code == 400)
    r = call("post", f"/api/orgs/{org_id}/retention/studies/{st_id}/archive", token=alice,
             json={"reason": "结题归档", "password": "alicepass1"})
    check("archive completed study", r.status_code == 200 and body(r).get("study", {}).get("archived") is True, str(body(r)))
    r = call("patch", f"/api/orgs/{org_id}/studies/{st_id}", token=alice, json={"title": "改标题"})
    check("archived study edit rejected", r.status_code == 409)
    r = call("post", f"/api/orgs/{org_id}/studies/{st_id}/links", token=alice,
             json={"linkType": "operator", "refId": bob_id})
    check("archived study link rejected", r.status_code == 409)
    r = call("get", f"/api/orgs/{org_id}/retention", token=bob)
    srow = next((s for s in body(r).get("studies", []) if s["id"] == st_id), {})
    check("member reads retention list", r.status_code == 200 and srow.get("archived") is True, str(body(r)))
    r = call("post", f"/api/orgs/{org_id}/retention/studies/{st_id}/unarchive", token=alice,
             json={"reason": "补充数据", "password": "alicepass1"})
    check("unarchive with e-sign", r.status_code == 200 and body(r).get("study", {}).get("archived") is False, str(body(r)))
    r = call("patch", f"/api/orgs/{org_id}/studies/{st_id}", token=alice, json={"title": "BPH-2026 28 天毒性试验（修订）"})
    check("unarchived study editable again", r.status_code == 200)

    # org delete requires e-sign
    r = call("delete", f"/api/orgs/{org_id}", token=alice, json={"reason": "测试"})
    check("org delete without e-sign rejected", r.status_code == 400)
    r = call("delete", f"/api/orgs/{org_id}", token=alice, json={"reason": "测试", "password": "alicepass1"})
    check("org delete with e-sign ok", r.status_code == 200)
    r = call("get", f"/api/orgs/{org_id}/inventory", token=alice)
    check("deleted org inaccessible", r.status_code == 404)

    # --- AI enhance proxy (domestic, login-gated; no DEEPSEEK key in test env) ---
    r = call("post", "/api/ai/protocol/enhance", json={"topic": "PCR"})
    check("ai enhance requires login", r.status_code == 401)
    r = call("post", "/api/ai/protocol/enhance", token=alice, json={})
    check("ai enhance empty input 400", r.status_code == 400)
    r = call("post", "/api/ai/protocol/enhance", token=alice, json={"topic": "PCR 实验", "draft": "步骤一"})
    check("ai enhance graceful without key", r.status_code == 200 and body(r).get("ai") is False)
    r = call("post", "/api/ai/section-draft", json={"section": "四、试验方法"})
    check("ai section-draft requires login", r.status_code == 401)
    r = call("post", "/api/ai/section-draft", token=alice, json={"title": "x"})
    check("ai section-draft empty section 400", r.status_code == 400)
    r = call("post", "/api/ai/section-draft", token=alice, json={"section": "四、试验方法", "title": "x"})
    check("ai section-draft graceful without key", r.status_code == 200 and body(r).get("ai") is False)

    print("\n" + "=" * 50)
    if FAILURES:
        print(f"FAILED {len(FAILURES)}: {FAILURES}")
    else:
        print("ALL CHECKS PASSED")
    return FAILURES


def main() -> int:
    failures = run_checks()
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
