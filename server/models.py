"""SQLAlchemy models for BioPharma Hub.

GLP-aligned design principles baked in from day one:
- Server-side timestamps (created_at/updated_at use the backend clock, never the client).
- Soft delete: records are never physically removed; deleted_at marks retirement.
- Versioning: mutable business records carry an integer `version` bumped on each change,
  and every change is mirrored into the append-only AuditLog (before/after snapshots).
- AuditLog is insert-only (no update/delete anywhere in the codebase).
- Signature provides 21 CFR Part 11 style e-signature scaffolding for sensitive actions.
"""
from __future__ import annotations

import datetime as dt

from sqlalchemy import (
    Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, Index,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


# Org-level membership roles. Super admin is a global flag on User, not a membership role.
ROLE_ORG_ADMIN = "org_admin"   # manages the org, members, codes, data
ROLE_QA = "qa"                 # GLP quality assurance: read + audit, cannot edit data
ROLE_SD = "sd"                 # GLP study director
ROLE_MEMBER = "member"         # ordinary user: uses org data
ORG_ROLES = (ROLE_ORG_ADMIN, ROLE_QA, ROLE_SD, ROLE_MEMBER)
# Roles allowed to manage an org and its members.
ORG_MANAGE_ROLES = (ROLE_ORG_ADMIN,)
# Roles allowed to read/write org experiment data (inventory).
ORG_DATA_ROLES = (ROLE_ORG_ADMIN, ROLE_SD, ROLE_MEMBER)
# Roles allowed to finalize/void study reports (GLP: SD authors and signs, admin oversees).
REPORT_SIGN_ROLES = (ROLE_ORG_ADMIN, ROLE_SD)

# Study report lifecycle.
REPORT_DRAFT = "draft"
REPORT_FINALIZED = "finalized"
REPORT_VOIDED = "voided"
REPORT_STATUSES = (REPORT_DRAFT, REPORT_FINALIZED, REPORT_VOIDED)

# Study protocol lifecycle: draft -> submitted -> approved / rejected (editable,
# resubmittable) -> voided. Approval requires a supervisor e-signature.
PROTOCOL_DRAFT = "draft"
PROTOCOL_SUBMITTED = "submitted"
PROTOCOL_APPROVED = "approved"
PROTOCOL_REJECTED = "rejected"
PROTOCOL_VOIDED = "voided"
PROTOCOL_STATUSES = (PROTOCOL_DRAFT, PROTOCOL_SUBMITTED, PROTOCOL_APPROVED,
                     PROTOCOL_REJECTED, PROTOCOL_VOIDED)
# Supervisor roles allowed to approve/reject protocols (never their own).
PROTOCOL_REVIEW_ROLES = (ROLE_ORG_ADMIN, ROLE_SD)

# Training record lifecycle: assigned (by SD/admin) -> signed (trainee e-signs
# the acknowledgement personally) -> voided (reason required). GLP: personnel
# must be trained on the SOP/protocol before performing the work; the signed
# record is the qualification evidence.
TRAINING_ASSIGNED = "assigned"
TRAINING_SIGNED = "signed"
TRAINING_VOIDED = "voided"
TRAINING_STATUSES = (TRAINING_ASSIGNED, TRAINING_SIGNED, TRAINING_VOIDED)
TRAINING_MANAGE_ROLES = (ROLE_ORG_ADMIN, ROLE_SD)
TRAINING_MATERIAL_TYPES = ("SOP", "试验方案", "仪器操作", "安全与合规", "其他")

# Equipment ledger lifecycle: in_use -> maintenance (under repair/calibration)
# -> retired (reason + e-signature, record kept forever). Calibration records
# are append-only; voiding one (e-signed) is the correction path.
EQUIP_IN_USE = "in_use"
EQUIP_MAINTENANCE = "maintenance"
EQUIP_RETIRED = "retired"
EQUIP_STATUSES = (EQUIP_IN_USE, EQUIP_MAINTENANCE, EQUIP_RETIRED)
EQUIP_MANAGE_ROLES = (ROLE_ORG_ADMIN, ROLE_SD)
CAL_RESULTS = ("合格", "不合格", "限用")

# Raw-data attachment whitelist (document / data / image formats seen in labs).
ATTACHMENT_ALLOWED_EXTS = (
    "pdf", "csv", "txt", "md", "doc", "docx", "xls", "xlsx", "ppt", "pptx",
    "png", "jpg", "jpeg", "gif", "bmp", "tif", "tiff", "zip",
)


class Base(DeclarativeBase):
    pass


class TimestampMixin:
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class SoftDeleteMixin:
    deleted_at: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), default=None, nullable=True)

    @property
    def is_deleted(self) -> bool:
        return self.deleted_at is not None


class User(Base, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    is_super_admin: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    disabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    def to_dict(self, include_admin: bool = True) -> dict:
        d = {
            "id": self.id,
            "username": self.username,
            "displayName": self.display_name,
        }
        if include_admin:
            d["isSuperAdmin"] = bool(self.is_super_admin)
            d["disabled"] = bool(self.disabled)
            d["createdAt"] = self.created_at.isoformat() if self.created_at else None
        return d


class Organization(Base, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "organizations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    org_code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False, index=True)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "orgCode": self.org_code,
            "createdBy": self.created_by,
            "createdAt": self.created_at.isoformat() if self.created_at else None,
        }


class Membership(Base, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "memberships"
    __table_args__ = (
        UniqueConstraint("user_id", "org_id", name="uq_membership_user_org"),
        Index("ix_membership_org", "org_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), nullable=False)
    role: Mapped[str] = mapped_column(String(20), default=ROLE_MEMBER, nullable=False)
    title: Mapped[str] = mapped_column(String(120), default="", nullable=False)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "userId": self.user_id,
            "orgId": self.org_id,
            "role": self.role,
            "title": self.title,
            "joinedAt": self.created_at.isoformat() if self.created_at else None,
        }


class InviteCode(Base, TimestampMixin, SoftDeleteMixin):
    """Code issued by a super admin; consumed to register (create) an organization."""
    __tablename__ = "invite_codes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False, index=True)
    note: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    expires_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    max_uses: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    use_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    def is_active(self) -> bool:
        if self.is_deleted:
            return False
        if self.max_uses and self.use_count >= self.max_uses:
            return False
        if self.expires_at is not None:
            exp = self.expires_at
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=dt.timezone.utc)
            if exp < utcnow():
                return False
        return True

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "code": self.code,
            "note": self.note,
            "createdBy": self.created_by,
            "expiresAt": self.expires_at.isoformat() if self.expires_at else None,
            "maxUses": self.max_uses,
            "useCount": self.use_count,
            "active": self.is_active(),
            "createdAt": self.created_at.isoformat() if self.created_at else None,
        }


class InventoryItem(Base, TimestampMixin, SoftDeleteMixin):
    """Org-scoped reagent/consumable ledger row (migrated from the old localStorage store)."""
    __tablename__ = "inventory_items"
    __table_args__ = (Index("ix_inventory_org", "org_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    category: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    spec: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    qty: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    unit: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    location: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    expiry: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    low: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    vendor: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    batch: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)

    # Field names accepted from the API / CSV, mapped to columns.
    received: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    opened: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    storage: Mapped[str] = mapped_column(String(120), default="", nullable=False)

    FIELDS = ("name", "category", "spec", "qty", "unit", "location",
              "expiry", "low", "note", "vendor", "batch",
              "received", "opened", "storage")

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "orgId": self.org_id,
            "name": self.name,
            "category": self.category,
            "spec": self.spec,
            "qty": self.qty,
            "unit": self.unit,
            "location": self.location,
            "expiry": self.expiry,
            "low": self.low,
            "note": self.note,
            "vendor": self.vendor,
            "batch": self.batch,
            "received": self.received,
            "opened": self.opened,
            "storage": self.storage,
            "version": self.version,
            "createdBy": self.created_by,
            "createdAt": self.created_at.isoformat() if self.created_at else None,
            "updatedAt": self.updated_at.isoformat() if self.updated_at else None,
        }


class AuditLog(Base):
    """Append-only audit trail. NEVER updated or deleted (GLP / ALCOA+)."""
    __tablename__ = "audit_log"
    __table_args__ = (
        Index("ix_audit_org", "org_id"),
        Index("ix_audit_entity", "entity_type", "entity_id"),
        Index("ix_audit_actor", "actor_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    actor_name: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    org_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    entity_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    before: Mapped[str] = mapped_column(Text, default="", nullable=False)
    after: Mapped[str] = mapped_column(Text, default="", nullable=False)
    reason: Mapped[str] = mapped_column(Text, default="", nullable=False)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "createdAt": self.created_at.isoformat() if self.created_at else None,
            "actorId": self.actor_id,
            "actorName": self.actor_name,
            "orgId": self.org_id,
            "action": self.action,
            "entityType": self.entity_type,
            "entityId": self.entity_id,
            "before": self.before,
            "after": self.after,
            "reason": self.reason,
        }


class Signature(Base):
    """21 CFR Part 11 style e-signature record for a sensitive action."""
    __tablename__ = "signatures"
    __table_args__ = (Index("ix_signature_record", "record_type", "record_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    username: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    record_type: Mapped[str] = mapped_column(String(40), nullable=False)
    record_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    meaning: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    signed_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "userId": self.user_id,
            "username": self.username,
            "recordType": self.record_type,
            "recordId": self.record_id,
            "meaning": self.meaning,
            "signedAt": self.signed_at.isoformat() if self.signed_at else None,
        }


class StudyReport(Base, TimestampMixin, SoftDeleteMixin):
    """GLP-style experiment result report (summary report elements, NMPA GLP ch.7).

    Lifecycle: draft -> finalized (locked, e-signed) -> voided (reason required).
    Sections mirror the seven summary-report elements; text is stored as-is.
    """
    __tablename__ = "study_reports"
    __table_args__ = (
        UniqueConstraint("org_id", "report_no", name="uq_study_report_org_no"),
        Index("ix_study_report_org", "org_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), nullable=False)
    report_no: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    study_type: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    objective: Mapped[str] = mapped_column(Text, default="", nullable=False)
    test_system: Mapped[str] = mapped_column(Text, default="", nullable=False)
    materials: Mapped[str] = mapped_column(Text, default="", nullable=False)
    methods: Mapped[str] = mapped_column(Text, default="", nullable=False)
    results: Mapped[str] = mapped_column(Text, default="", nullable=False)
    deviations: Mapped[str] = mapped_column(Text, default="", nullable=False)
    conclusion: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default=REPORT_DRAFT, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    finalized_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finalized_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    void_reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # Source protocol (study_protocols.id) when the report was created from an
    # approved protocol. Plain integer, not a DB-level FK: the column is added to
    # pre-existing tables by db._migrate(), which cannot attach constraints.
    protocol_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Editable section/content fields accepted from the API.
    FIELDS = ("title", "study_type", "objective", "test_system", "materials",
              "methods", "results", "deviations", "conclusion")
    SECTION_LABELS = (
        ("objective", "研究目的"),
        ("test_system", "试验系统"),
        ("materials", "材料与试剂"),
        ("methods", "试验方法"),
        ("results", "试验结果"),
        ("deviations", "偏离说明"),
        ("conclusion", "结论"),
    )

    def to_dict(self, include_sections: bool = True) -> dict:
        d = {
            "id": self.id,
            "orgId": self.org_id,
            "reportNo": self.report_no,
            "title": self.title,
            "studyType": self.study_type,
            "status": self.status,
            "version": self.version,
            "createdBy": self.created_by,
            "finalizedAt": self.finalized_at.isoformat() if self.finalized_at else None,
            "finalizedBy": self.finalized_by,
            "voidReason": self.void_reason,
            "protocolId": self.protocol_id,
            "createdAt": self.created_at.isoformat() if self.created_at else None,
            "updatedAt": self.updated_at.isoformat() if self.updated_at else None,
        }
        if include_sections:
            for f, _label in self.SECTION_LABELS:
                d[f] = getattr(self, f)
        return d


class StudyProtocol(Base, TimestampMixin, SoftDeleteMixin):
    """GLP study protocol: written before the study, approved by a supervisor.

    Lifecycle: draft -> submitted -> approved (locked, e-signed) / rejected
    (author edits and resubmits) -> voided (reason required). The first four
    sections mirror StudyReport so an approved protocol can seed a report
    (see REPORT_SHARED_FIELDS and routes/protocols.py to-report).
    """
    __tablename__ = "study_protocols"
    __table_args__ = (
        UniqueConstraint("org_id", "protocol_no", name="uq_study_protocol_org_no"),
        Index("ix_study_protocol_org", "org_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), nullable=False)
    protocol_no: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    study_type: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    objective: Mapped[str] = mapped_column(Text, default="", nullable=False)
    test_system: Mapped[str] = mapped_column(Text, default="", nullable=False)
    materials: Mapped[str] = mapped_column(Text, default="", nullable=False)
    methods: Mapped[str] = mapped_column(Text, default="", nullable=False)
    schedule: Mapped[str] = mapped_column(Text, default="", nullable=False)
    statistics: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default=PROTOCOL_DRAFT, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    submitted_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    reviewed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_comment: Mapped[str] = mapped_column(Text, default="", nullable=False)
    void_reason: Mapped[str] = mapped_column(Text, default="", nullable=False)

    FIELDS = ("title", "study_type", "objective", "test_system", "materials",
              "methods", "schedule", "statistics")
    SECTION_LABELS = (
        ("objective", "研究目的"),
        ("test_system", "试验系统"),
        ("materials", "材料与试剂"),
        ("methods", "试验方法"),
        ("schedule", "时间安排"),
        ("statistics", "检测指标与统计方法"),
    )
    # Sections copied verbatim into a StudyReport created from an approved protocol.
    REPORT_SHARED_FIELDS = ("objective", "test_system", "materials", "methods")

    def to_dict(self, include_sections: bool = True) -> dict:
        d = {
            "id": self.id,
            "orgId": self.org_id,
            "protocolNo": self.protocol_no,
            "title": self.title,
            "studyType": self.study_type,
            "status": self.status,
            "version": self.version,
            "createdBy": self.created_by,
            "submittedAt": self.submitted_at.isoformat() if self.submitted_at else None,
            "reviewedBy": self.reviewed_by,
            "reviewedAt": self.reviewed_at.isoformat() if self.reviewed_at else None,
            "reviewComment": self.review_comment,
            "voidReason": self.void_reason,
            "createdAt": self.created_at.isoformat() if self.created_at else None,
            "updatedAt": self.updated_at.isoformat() if self.updated_at else None,
        }
        if include_sections:
            for f, _label in self.SECTION_LABELS:
                d[f] = getattr(self, f)
        return d


class ReportAttachment(Base, TimestampMixin, SoftDeleteMixin):
    """Append-only raw-data file linked to a study report.

    Files live on disk (Config.RAW_DATA_DIR) under UUID names and are NEVER
    overwritten: a "modification" uploads a new row and marks the old one
    `superseded`. sha256 is the tamper-evidence fingerprint (ALCOA+). Soft-deleted
    rows keep their file on disk per GLP retention requirements.
    """
    __tablename__ = "report_attachments"
    __table_args__ = (Index("ix_attachment_report", "report_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), nullable=False)
    report_id: Mapped[int] = mapped_column(ForeignKey("study_reports.id"), nullable=False)
    stored_name: Mapped[str] = mapped_column(String(120), nullable=False)
    original_name: Mapped[str] = mapped_column(String(255), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    replaces_id: Mapped[int | None] = mapped_column(
        ForeignKey("report_attachments.id"), nullable=True)
    superseded: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "reportId": self.report_id,
            "originalName": self.original_name,
            "sizeBytes": self.size_bytes,
            "sha256": self.sha256,
            "replacesId": self.replaces_id,
            "superseded": bool(self.superseded),
            "createdBy": self.created_by,
            "createdAt": self.created_at.isoformat() if self.created_at else None,
        }


class TrainingRecord(Base, TimestampMixin, SoftDeleteMixin):
    """GLP training & qualification record: assigned by SD/admin, personally
    acknowledged (e-signed) by the trainee. A signed record is the evidence
    that the person is qualified for the covered SOP/protocol/operation.

    Lifecycle: assigned -> signed (locked) / voided (reason + e-signature).
    `due_date` marks retraining expiry; overdue assigned records are flagged
    in the UI so supervisors can chase sign-off.
    """
    __tablename__ = "training_records"
    __table_args__ = (
        UniqueConstraint("org_id", "training_no", name="uq_training_org_no"),
        Index("ix_training_org", "org_id"),
        Index("ix_training_trainee", "trainee_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), nullable=False)
    training_no: Mapped[str] = mapped_column(String(64), nullable=False)
    trainee_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    trainer_name: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    topic: Mapped[str] = mapped_column(String(200), nullable=False)
    material_type: Mapped[str] = mapped_column(String(40), default="其他", nullable=False)
    protocol_id: Mapped[int | None] = mapped_column(
        ForeignKey("study_protocols.id"), nullable=True)
    training_date: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    due_date: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    content: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default=TRAINING_ASSIGNED, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    signed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    void_reason: Mapped[str] = mapped_column(Text, default="", nullable=False)

    FIELDS = ("trainer_name", "topic", "material_type", "content")

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "orgId": self.org_id,
            "trainingNo": self.training_no,
            "traineeId": self.trainee_id,
            "trainerName": self.trainer_name,
            "topic": self.topic,
            "materialType": self.material_type,
            "protocolId": self.protocol_id,
            "trainingDate": self.training_date.isoformat() if self.training_date else None,
            "dueDate": self.due_date.isoformat() if self.due_date else None,
            "content": self.content,
            "status": self.status,
            "version": self.version,
            "createdBy": self.created_by,
            "signedAt": self.signed_at.isoformat() if self.signed_at else None,
            "voidReason": self.void_reason,
            "createdAt": self.created_at.isoformat() if self.created_at else None,
            "updatedAt": self.updated_at.isoformat() if self.updated_at else None,
        }


class Equipment(Base, TimestampMixin, SoftDeleteMixin):
    """GLP equipment/instrument ledger row: identity, location, custodian,
    qualification dates (IQ/OQ/PQ) and the calibration/maintenance schedule.

    Lifecycle: in_use -> maintenance -> retired (reason + e-signature; the row
    is never deleted). `next_cal_date` / `next_maint_date` drive the overdue
    reminders; an instrument past its calibration date must not be used for
    GLP raw-data generation (surfaced as 超期 in the UI).
    """
    __tablename__ = "equipment"
    __table_args__ = (
        UniqueConstraint("org_id", "equip_no", name="uq_equipment_org_no"),
        Index("ix_equipment_org", "org_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), nullable=False)
    equip_no: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    model: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    manufacturer: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    serial_no: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    location: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    custodian: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default=EQUIP_IN_USE, nullable=False)
    purchase_date: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    commission_date: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    iq_date: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    oq_date: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    pq_date: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_cal_date: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_cal_date: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_maint_date: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    retired_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retire_reason: Mapped[str] = mapped_column(Text, default="", nullable=False)

    FIELDS = ("name", "model", "manufacturer", "serial_no", "location",
              "custodian", "status", "notes")
    DATE_FIELDS = ("purchase_date", "commission_date", "iq_date", "oq_date",
                   "pq_date", "next_cal_date", "next_maint_date")

    def to_dict(self) -> dict:
        d = {
            "id": self.id,
            "orgId": self.org_id,
            "equipNo": self.equip_no,
            "status": self.status,
            "version": self.version,
            "createdBy": self.created_by,
            "retiredAt": self.retired_at.isoformat() if self.retired_at else None,
            "retireReason": self.retire_reason,
            "createdAt": self.created_at.isoformat() if self.created_at else None,
            "updatedAt": self.updated_at.isoformat() if self.updated_at else None,
        }
        for f in self.FIELDS:
            d[f] = getattr(self, f)
        for f in self.DATE_FIELDS + ("last_cal_date",):
            v = getattr(self, f)
            d["".join(w.capitalize() if i else w for i, w in enumerate(f.split("_")))] = \
                v.isoformat() if v else None
        return d


class CalibrationRecord(Base, TimestampMixin, SoftDeleteMixin):
    """Append-only calibration/maintenance event for one instrument.

    Creating a record also refreshes the instrument's last/next calibration
    dates (audited). Voiding (reason + e-signature) is the only correction
    path; a voided record no longer counts toward the schedule.
    """
    __tablename__ = "calibration_records"
    __table_args__ = (Index("ix_calibration_equip", "equipment_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), nullable=False)
    equipment_id: Mapped[int] = mapped_column(ForeignKey("equipment.id"), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), default="校准", nullable=False)
    performed_date: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    due_date: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    result: Mapped[str] = mapped_column(String(20), default="合格", nullable=False)
    certificate_no: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    agency: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    performer: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    void_reason: Mapped[str] = mapped_column(Text, default="", nullable=False)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "equipmentId": self.equipment_id,
            "kind": self.kind,
            "performedDate": self.performed_date.isoformat() if self.performed_date else None,
            "dueDate": self.due_date.isoformat() if self.due_date else None,
            "result": self.result,
            "certificateNo": self.certificate_no,
            "agency": self.agency,
            "performer": self.performer,
            "notes": self.notes,
            "createdBy": self.created_by,
            "voidReason": self.void_reason,
            "createdAt": self.created_at.isoformat() if self.created_at else None,
        }


# Solution preparation records: append-only; void (reason + e-sign) corrects.
PREP_MANAGE_ROLES = (ROLE_ORG_ADMIN, ROLE_SD)

# Environmental monitoring: areas define the acceptance limits and the maximum
# gap between readings; readings are append-only server-timestamped events.
ENV_MANAGE_ROLES = (ROLE_ORG_ADMIN, ROLE_SD)

# Study lifecycle: planned -> ongoing -> completed. Links are append-only and
# carry a denormalized snapshot (lot no / protocol version / equipment no /
# name) so the traceability chain survives later edits of the source records.
STUDY_PLANNED = "planned"
STUDY_ONGOING = "ongoing"
STUDY_COMPLETED = "completed"
STUDY_STATUSES = (STUDY_PLANNED, STUDY_ONGOING, STUDY_COMPLETED)
STUDY_MANAGE_ROLES = (ROLE_ORG_ADMIN, ROLE_SD)
STUDY_LINK_TYPES = ("protocol", "reagent", "equipment", "operator", "report")


class PrepRecord(Base, TimestampMixin, SoftDeleteMixin):
    """Solution/reagent preparation record (GLP: 配制记录).

    Append-only: who prepared what from which lot, concentration, method and
    the use-by date. Voiding (reason + e-signature) is the correction path.
    """
    __tablename__ = "prep_records"
    __table_args__ = (Index("ix_prep_org", "org_id"), Index("ix_prep_item", "item_id"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), nullable=False)
    item_id: Mapped[int | None] = mapped_column(ForeignKey("inventory_items.id"), nullable=True)
    solution_name: Mapped[str] = mapped_column(String(200), nullable=False)
    batch_no: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    prep_date: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    expiry_date: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    concentration: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    method: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    void_reason: Mapped[str] = mapped_column(Text, default="", nullable=False)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "itemId": self.item_id,
            "solutionName": self.solution_name,
            "batchNo": self.batch_no,
            "prepDate": self.prep_date,
            "expiryDate": self.expiry_date,
            "concentration": self.concentration,
            "method": self.method,
            "createdBy": self.created_by,
            "voidReason": self.void_reason,
            "createdAt": self.created_at.isoformat() if self.created_at else None,
        }


class EnvArea(Base, TimestampMixin, SoftDeleteMixin):
    """Monitored environment area with acceptance limits (temp °C, RH %) and
    the maximum allowed gap between two readings (GLP 环境监控)."""
    __tablename__ = "env_areas"
    __table_args__ = (Index("ix_env_area_org", "org_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    temp_min: Mapped[float | None] = mapped_column(nullable=True)
    temp_max: Mapped[float | None] = mapped_column(nullable=True)
    rh_min: Mapped[float | None] = mapped_column(nullable=True)
    rh_max: Mapped[float | None] = mapped_column(nullable=True)
    interval_hours: Mapped[int] = mapped_column(Integer, default=24, nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "orgId": self.org_id,
            "name": self.name,
            "tempMin": self.temp_min,
            "tempMax": self.temp_max,
            "rhMin": self.rh_min,
            "rhMax": self.rh_max,
            "intervalHours": self.interval_hours,
            "note": self.note,
            "createdAt": self.created_at.isoformat() if self.created_at else None,
        }


class EnvReading(Base, TimestampMixin, SoftDeleteMixin):
    """Append-only temperature/humidity reading. recorded_at is server time
    (Contemporaneous); voiding (reason + e-signature) is the correction path."""
    __tablename__ = "env_readings"
    __table_args__ = (Index("ix_env_reading_area", "area_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), nullable=False)
    area_id: Mapped[int] = mapped_column(ForeignKey("env_areas.id"), nullable=False)
    temp: Mapped[float | None] = mapped_column(nullable=True)
    rh: Mapped[float | None] = mapped_column(nullable=True)
    recorded_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    note: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    void_reason: Mapped[str] = mapped_column(Text, default="", nullable=False)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "areaId": self.area_id,
            "temp": self.temp,
            "rh": self.rh,
            "recordedAt": self.recorded_at.isoformat() if self.recorded_at else None,
            "note": self.note,
            "createdBy": self.created_by,
            "voidReason": self.void_reason,
            "createdAt": self.created_at.isoformat() if self.created_at else None,
        }


class Study(Base, TimestampMixin, SoftDeleteMixin):
    """GLP study entity: ties an approved protocol, its study director and —
    via append-only StudyLinks — every reagent lot, instrument, operator and
    report used, forming the full traceability chain
    (study → protocol version → lot → instrument → operator → raw data)."""
    __tablename__ = "studies"
    __table_args__ = (
        UniqueConstraint("org_id", "study_no", name="uq_study_org_no"),
        Index("ix_study_org", "org_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), nullable=False)
    study_no: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    protocol_id: Mapped[int | None] = mapped_column(ForeignKey("study_protocols.id"), nullable=True)
    sd_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default=STUDY_PLANNED, nullable=False)
    start_date: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    end_date: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    archived_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    archive_reason: Mapped[str] = mapped_column(String(2000), default="", nullable=False)

    FIELDS = ("title", "summary")

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "orgId": self.org_id,
            "studyNo": self.study_no,
            "title": self.title,
            "protocolId": self.protocol_id,
            "sdId": self.sd_id,
            "status": self.status,
            "startDate": self.start_date,
            "endDate": self.end_date,
            "summary": self.summary,
            "version": self.version,
            "createdBy": self.created_by,
            "archived": bool(self.archived_at),
            "archivedAt": self.archived_at.isoformat() if self.archived_at else None,
            "archiveReason": self.archive_reason,
            "createdAt": self.created_at.isoformat() if self.created_at else None,
            "updatedAt": self.updated_at.isoformat() if self.updated_at else None,
        }


class StudyLink(Base, TimestampMixin, SoftDeleteMixin):
    """Append-only traceability edge. `snapshot` freezes the human-readable
    identity (lot no / protocol version / equipment no / person name / report
    no) at link time so the chain stays truthful after later edits."""
    __tablename__ = "study_links"
    __table_args__ = (Index("ix_study_link_study", "study_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), nullable=False)
    study_id: Mapped[int] = mapped_column(ForeignKey("studies.id"), nullable=False)
    link_type: Mapped[str] = mapped_column(String(20), nullable=False)
    ref_id: Mapped[int] = mapped_column(Integer, nullable=False)
    snapshot: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    note: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "studyId": self.study_id,
            "linkType": self.link_type,
            "refId": self.ref_id,
            "snapshot": self.snapshot,
            "note": self.note,
            "createdBy": self.created_by,
            "createdAt": self.created_at.isoformat() if self.created_at else None,
        }


QA_DEVIATION = "deviation"
QA_NONCONFORMANCE = "nonconformance"
QA_CAPA = "capa"
QA_FINDING = "finding"
QA_KINDS = (QA_DEVIATION, QA_NONCONFORMANCE, QA_CAPA, QA_FINDING)
QA_OPEN = "open"
QA_INVESTIGATING = "investigating"
QA_REVIEWING = "reviewing"
QA_CLOSED = "closed"
QA_STATUSES = (QA_OPEN, QA_INVESTIGATING, QA_REVIEWING, QA_CLOSED)
QA_SEVERITIES = ("minor", "major", "critical")
QA_REVIEW_ROLES = (ROLE_ORG_ADMIN, ROLE_QA)
QA_ADVANCE_ROLES = (ROLE_ORG_ADMIN, ROLE_QA, ROLE_SD)
QA_PLAN_PLANNED = "planned"
QA_PLAN_COMPLETED = "completed"
QA_PLAN_STATUSES = (QA_PLAN_PLANNED, QA_PLAN_COMPLETED)
QA_ENTITY_TYPES = ("study", "protocol", "report", "equipment", "reagent", "env", "training", "other")

RETENTION_RECORD_TYPES = ("study", "report", "protocol", "equipment", "training", "env", "qa")
RETENTION_MANAGE_ROLES = (ROLE_ORG_ADMIN, ROLE_SD)


class QAPlan(Base, TimestampMixin, SoftDeleteMixin):
    """Scheduled QA audit plan (GLP 审计计划). Findings are QACases with
    kind=finding linked back via plan_id."""
    __tablename__ = "qa_plans"
    __table_args__ = (
        UniqueConstraint("org_id", "plan_no", name="uq_qa_plan_org_no"),
        Index("ix_qa_plan_org", "org_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), nullable=False)
    plan_no: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    scope: Mapped[str] = mapped_column(Text, default="", nullable=False)
    planned_date: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    auditor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default=QA_PLAN_PLANNED, nullable=False)
    completed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "orgId": self.org_id,
            "planNo": self.plan_no,
            "title": self.title,
            "scope": self.scope,
            "plannedDate": self.planned_date,
            "auditorId": self.auditor_id,
            "status": self.status,
            "completedAt": self.completed_at.isoformat() if self.completed_at else None,
            "version": self.version,
            "createdBy": self.created_by,
            "createdAt": self.created_at.isoformat() if self.created_at else None,
            "updatedAt": self.updated_at.isoformat() if self.updated_at else None,
        }


class QACase(Base, TimestampMixin, SoftDeleteMixin):
    """Deviation / nonconformance / CAPA / audit finding (GLP QA 审核工作流).

    Lifecycle: open → investigating → reviewing → closed. Closing is QA-only
    and requires a reason plus an e-signature; every step is audited. The
    linked entity is a loose reference (type + free-text snapshot) so a case
    can point at any record without a hard FK.
    """
    __tablename__ = "qa_cases"
    __table_args__ = (
        UniqueConstraint("org_id", "case_no", name="uq_qa_case_org_no"),
        Index("ix_qa_case_org", "org_id"),
        Index("ix_qa_case_plan", "plan_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), nullable=False)
    case_no: Mapped[str] = mapped_column(String(64), nullable=False)
    plan_id: Mapped[int | None] = mapped_column(ForeignKey("qa_plans.id"), nullable=True)
    kind: Mapped[str] = mapped_column(String(24), default=QA_DEVIATION, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    entity_type: Mapped[str] = mapped_column(String(24), default="", nullable=False)
    entity_ref: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    severity: Mapped[str] = mapped_column(String(16), default="minor", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default=QA_OPEN, nullable=False)
    investigation: Mapped[str] = mapped_column(Text, default="", nullable=False)
    corrective_action: Mapped[str] = mapped_column(Text, default="", nullable=False)
    close_reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    closed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    raised_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "orgId": self.org_id,
            "caseNo": self.case_no,
            "planId": self.plan_id,
            "kind": self.kind,
            "title": self.title,
            "description": self.description,
            "entityType": self.entity_type,
            "entityRef": self.entity_ref,
            "severity": self.severity,
            "status": self.status,
            "investigation": self.investigation,
            "correctiveAction": self.corrective_action,
            "closeReason": self.close_reason,
            "closedAt": self.closed_at.isoformat() if self.closed_at else None,
            "version": self.version,
            "raisedBy": self.raised_by,
            "createdAt": self.created_at.isoformat() if self.created_at else None,
            "updatedAt": self.updated_at.isoformat() if self.updated_at else None,
        }


class RetentionPolicy(Base, TimestampMixin, SoftDeleteMixin):
    """Per-record-type retention period (GLP 记录保留). Archived records stay
    read-only but visible to org members (受控访问)."""
    __tablename__ = "retention_policies"
    __table_args__ = (
        UniqueConstraint("org_id", "record_type", name="uq_retention_org_type"),
        Index("ix_retention_org", "org_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), nullable=False)
    record_type: Mapped[str] = mapped_column(String(32), nullable=False)
    retention_years: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    note: Mapped[str] = mapped_column(String(2000), default="", nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "orgId": self.org_id,
            "recordType": self.record_type,
            "retentionYears": self.retention_years,
            "note": self.note,
            "version": self.version,
            "createdBy": self.created_by,
            "createdAt": self.created_at.isoformat() if self.created_at else None,
            "updatedAt": self.updated_at.isoformat() if self.updated_at else None,
        }
