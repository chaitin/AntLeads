"""Task API schemas."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

from packages.core.models.task import TaskPriority, TaskStatus, TaskType


class TaskCreateRequest(BaseModel):
    """Request schema for creating a task."""

    lead_id: UUID
    title: str = Field(..., min_length=1, max_length=200)
    description: str | None = None
    task_type: TaskType
    priority: TaskPriority = TaskPriority.MEDIUM
    assigned_to: UUID | None = None
    due_date: datetime | None = None
    reminder_at: datetime | None = None


class TaskUpdateRequest(BaseModel):
    """Request schema for updating a task."""

    title: str | None = Field(None, min_length=1, max_length=200)
    description: str | None = None
    task_type: TaskType | None = None
    status: TaskStatus | None = None
    priority: TaskPriority | None = None
    assigned_to: UUID | None = None
    due_date: datetime | None = None
    reminder_at: datetime | None = None


class TaskResponse(BaseModel):
    """Response schema for task data."""

    id: UUID
    lead_id: UUID
    title: str
    description: str | None
    task_type: TaskType
    status: TaskStatus
    priority: TaskPriority
    assigned_to: UUID | None
    due_date: datetime | None
    reminder_at: datetime | None
    completed_at: datetime | None
    completed_by: UUID | None
    created_at: datetime
    updated_at: datetime


class TaskListResponse(BaseModel):
    """Response schema for paginated task list."""

    tasks: list[TaskResponse]
    total: int
    page: int
    page_size: int
    total_pages: int
