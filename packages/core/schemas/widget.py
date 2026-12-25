"""Widget API schemas."""

from pydantic import BaseModel, Field


class WidgetCreateRequest(BaseModel):
    """Request schema for creating a widget."""

    name: str = Field(..., min_length=1, max_length=100)
    title: str = Field(default="Get in Touch")
    description: str | None = Field(
        default="Fill out the form below and we'll get back to you soon."
    )
    submit_button_text: str = Field(default="Submit")
    success_message: str = Field(default="Thank you! We'll be in touch soon.")
    fields: list[str] = Field(
        default=["name", "email", "phone", "company", "estimated_value", "message"]
    )
    primary_color: str = Field(default="#3b82f6")
    button_position: str = Field(default="bottom-right")
    auto_open: bool = Field(default=False)
    auto_open_delay: int = Field(default=5)


class WidgetUpdateRequest(BaseModel):
    """Request schema for updating a widget."""

    name: str | None = Field(None, min_length=1, max_length=100)
    title: str | None = None
    description: str | None = None
    submit_button_text: str | None = None
    success_message: str | None = None
    fields: list[str] | None = None
    primary_color: str | None = None
    button_position: str | None = None
    auto_open: bool | None = None
    auto_open_delay: int | None = None
    is_active: bool | None = None


class WidgetFormSubmission(BaseModel):
    """Form data submitted from widget."""

    widget_id: str = Field(..., description="Public widget ID")
    name: str = Field(..., min_length=1)
    email: str | None = None
    phone: str | None = None
    company: str | None = None
    message: str | None = None
    estimated_value: float | None = Field(None, description="Estimated value/budget")
    url: str | None = Field(None, description="URL where form was submitted")
    referrer: str | None = None


class WidgetConfigResponse(BaseModel):
    """Public widget configuration (without sensitive data)."""

    widget_id: str
    title: str
    description: str | None
    submit_button_text: str
    success_message: str
    fields: list[str]
    primary_color: str
    button_position: str
    auto_open: bool
    auto_open_delay: int
