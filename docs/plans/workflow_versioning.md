# Plan: Workflow Versioning

> Status: not started · #6 in [`whats_left.md`](../whats_left.md) · Checked against the code 2026-12-30

## Problem

`WorkflowService.update_config` raises `workflow.version`, but it overwrites the old config. Nothing
keeps earlier versions, so an edit cannot be undone.

## Backend

**1. Table:** add `workflow/models/workflow_version.py`, import it in `core/models.py`, and generate
the migration.

```python
class WorkflowVersion(Base):
    __tablename__ = "workflow_versions"
    __table_args__ = (UniqueConstraint("workflow_id", "version"),)

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    workflow_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workflows.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    config: Mapped[dict] = mapped_column(JSONB, nullable=False)
    ui_metadata: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
```

**2. Snapshot:** in `update_config`, save the current state before changing it.

```python
db.add(
    WorkflowVersion(
        workflow_id=workflow.id,
        version=workflow.version,  # the version being replaced
        config=workflow.config,
        ui_metadata=workflow.ui_metadata or {},
    )
)
```

Keep using `flush`. The router commits, so the snapshot and the edit are saved together.

**3. Rollback, optional:**

- `GET /workflow/{id}/versions` lists the versions.
- `POST /workflow/{id}/rollback/{version}` applies an old version as a new edit, so it can be undone
  too. It must check ownership and also update the Prefect deployment, as `update-config` does.

Fix #27 before rollback. Otherwise a restored cron would not change the schedule.

## Tests

- Two updates leave `version == 3` and two snapshots, in order
- Deleting the workflow deletes its snapshots
- Rollback restores the config and adds a version
- Another user gets 404
