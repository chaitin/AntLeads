"""Task-related business models."""

from datetime import datetime
from enum import Enum
from uuid import UUID

from pydantic import BaseModel


class TaskType(str, Enum):
    """Task type enumeration."""

    CALL = "call"
    EMAIL = "email"
    MEETING = "meeting"
    FOLLOW_UP = "follow_up"
    PROPOSAL = "proposal"
    DEMO = "demo"
    NOTE = "note"
    OTHER = "other"


class TaskStatus(str, Enum):
    """Task status enumeration."""

    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    OVERDUE = "overdue"


class TaskPriority(str, Enum):
    """Task priority enumeration."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    URGENT = "urgent"


class Task(BaseModel):
    """Task business model."""

    id: UUID | None = None
    lead_id: UUID
    title: str
    description: str | None = None
    task_type: TaskType
    status: TaskStatus | None = TaskStatus.PENDING
    priority: TaskPriority | None = TaskPriority.MEDIUM

    # Assignment
    assigned_to: UUID | None = None

    # Scheduling
    due_date: datetime | None = None
    reminder_at: datetime | None = None

    # Completion
    completed_at: datetime | None = None
    completed_by: UUID | None = None

    # Timestamps
    created_at: datetime | None = None
    updated_at: datetime | None = None
