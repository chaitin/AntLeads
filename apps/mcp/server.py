"""uPlay Leads MCP server (stdio and Streamable HTTP)."""

import asyncio
import os
from typing import Any

import uvicorn
from starlette.responses import JSONResponse

from apps.mcp import service
from apps.mcp.client import AntLeadsClient, AntLeadsError
from apps.mcp.context import acting_scopes, acting_tag, acting_user, get_acting_scopes
from mcp.server import MCPServer
from mcp.server.mcpserver import Context

mcp = MCPServer(
    "uPlay Leads",
    instructions=(
        "uPlay Leads company-centric CRM. Use list_companies/get_company for companies and their "
        "contacts/timeline, create_company/update_company for canonical negotiation fields, "
        "add_company_contact/update_company_contact for decision roles, and add_company_touch for "
        "timeline touches. Legacy list_leads/get_lead/create_lead/update_lead/add_lead_interaction/"
        "delete_lead remain compatible; linked lead negotiation fields delegate to the company. "
        "Use list_team_users for responsibles and list_lead_options for valid values. The former "
        "'archived' stage is merged into 'lost'; companies use archived_at separately."
    ),
    version="0.1.0",
)


def _client() -> AntLeadsClient:
    return AntLeadsClient()


@mcp.tool()
def list_leads(
    search: str | None = None,
    stage: str | None = None,
    source: str | None = None,
    owner: str | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    """List leads, optionally filtered by search (name/company/email), stage, source or owner."""
    require_scope("leads:read")
    return service.list_leads(
        _client(), search=search, stage=stage, source=source, owner=owner, limit=limit
    )


@mcp.tool()
def get_lead(lead_id: str) -> dict[str, Any]:
    """Get one lead by ID, including contact info, next message and touches/interactions history."""
    require_scope("leads:read")
    return service.get_lead(_client(), lead_id)


@mcp.tool()
def create_lead(
    name: str,
    source: str = "referral",
    stage: str = "new",
    score: int | None = None,
    estimated_value: float | None = None,
    owner: str | None = None,
    next_action_date: str | None = None,
    email: str | None = None,
    phone: str | None = None,
    company: str | None = None,
    title: str | None = None,
    sector: str | None = None,
    city: str | None = None,
    linkedin: str | None = None,
    site: str | None = None,
    website: str | None = None,
    aniversario: str | None = None,
    next_message: str | None = None,
    proximaMensagem: str | None = None,
    touches: list[dict[str, Any]] | None = None,
    tags: list[str] | None = None,
    notes: str | None = None,
    decision_role: str | None = None,
    ctx: Context = None,
) -> dict[str, Any]:
    """Create a lead. source: web_form, referral, event, google_ads, linkedin, landing_page, meta_ads, tiktok_ads, import, direct, other. stage: new, contacted, qualified, proposal, won, lost. score is 0-100; when omitted it is calculated by the scoring algorithm. next_action_date is YYYY-MM-DD. linkedin is normalized to https://www.linkedin.com/... and site/website are the company website URL stored in contact_info; aniversario is short birthday text (e.g. '16 de outubro') stored in contact_info. proximaMensagem (alias next_message) is the next outreach draft (max 2000 chars). touches is an optional list of {channel/type, date, summary/resumo, text/texto} appended to the touch history. owner defaults to the authenticated API key user when omitted."""
    require_scope("leads:write")
    return service.create_lead(
        _client(),
        name=name,
        source=source,
        stage=stage,
        score=score,
        estimated_value=estimated_value,
        owner=owner,
        next_action_date=next_action_date,
        email=email,
        phone=phone,
        company=company,
        title=title,
        sector=sector,
        city=city,
        linkedin=linkedin,
        site=site,
        website=website,
        aniversario=aniversario,
        next_message=next_message,
        proximaMensagem=proximaMensagem,
        touches=touches,
        tags=tags,
        notes=notes,
        decision_role=decision_role,
        agent_tag=detect_client_tag(ctx),
    )


@mcp.tool()
def update_lead(
    lead_id: str,
    name: str | None = None,
    source: str | None = None,
    stage: str | None = None,
    score: int | None = None,
    estimated_value: float | None = None,
    owner: str | None = None,
    next_action_date: str | None = None,
    email: str | None = None,
    phone: str | None = None,
    company: str | None = None,
    title: str | None = None,
    sector: str | None = None,
    city: str | None = None,
    linkedin: str | None = None,
    site: str | None = None,
    website: str | None = None,
    aniversario: str | None = None,
    next_message: str | None = None,
    proximaMensagem: str | None = None,
    touches: list[dict[str, Any]] | None = None,
    tags: list[str] | None = None,
    notes: str | None = None,
    decision_role: str | None = None,
) -> dict[str, Any]:
    """Update only the provided fields of a lead. stage: new, contacted, qualified, proposal, won, lost. score is 0-100. next_action_date is YYYY-MM-DD or empty string to clear. linkedin, site/website and aniversario are merged into contact_info; proximaMensagem (alias next_message) is the next outreach draft (max 2000 chars). touches is an optional list of {channel/type, date, summary/resumo, text/texto} appended to the touch history."""
    require_scope("leads:write")
    return service.update_lead(
        _client(),
        lead_id=lead_id,
        name=name,
        source=source,
        stage=stage,
        score=score,
        estimated_value=estimated_value,
        owner=owner,
        next_action_date=next_action_date,
        email=email,
        phone=phone,
        company=company,
        title=title,
        sector=sector,
        city=city,
        linkedin=linkedin,
        site=site,
        website=website,
        aniversario=aniversario,
        next_message=next_message,
        proximaMensagem=proximaMensagem,
        touches=touches,
        tags=tags,
        notes=notes,
        decision_role=decision_role,
    )


@mcp.tool()
def add_lead_interaction(
    lead_id: str,
    interaction_type: str,
    text: str,
    date: str | None = None,
    summary: str | None = None,
) -> dict[str, Any]:
    """Register a touch/interaction on a lead. interaction_type/channel: call, email, whatsapp, linkedin, linkedin_inmail, meeting, phone, note. date is YYYY-MM-DD (defaults to today); summary is a one-line summary; text is the full touch text."""
    require_scope("leads:write")
    return service.add_lead_interaction(
        _client(),
        lead_id=lead_id,
        interaction_type=interaction_type,
        text=text,
        date=date,
        summary=summary,
    )


@mcp.tool()
def delete_lead(lead_id: str) -> dict[str, Any]:
    """Permanently delete a lead by ID. This cannot be undone."""
    require_scope("leads:write")
    return service.delete_lead(_client(), lead_id)


@mcp.tool()
def list_companies() -> dict[str, Any]:
    """List companies with contact and touch counts."""
    require_scope("leads:read")
    return service.list_companies(_client())


@mcp.tool()
def get_company(company_id: str) -> dict[str, Any]:
    """Get a company by ID with contacts, decision roles and consolidated touch timeline."""
    require_scope("leads:read")
    return service.get_company(_client(), company_id)


@mcp.tool()
def create_company(
    name: str,
    sector: str | None = None,
    city: str | None = None,
    site: str | None = None,
    stage: str = "new",
    owner: str | None = None,
    estimated_value: float | None = None,
    next_action_date: str | None = None,
    next_message: str | None = None,
    next_touch_date: str | None = None,
    archived_at: str | None = None,
) -> dict[str, Any]:
    """Create a company; stage is one of new, contacted, qualified, proposal, won, lost. Dates are YYYY-MM-DD; next_message max 2000 chars; owner defaults to the API key user."""
    require_scope("leads:write")
    return service.create_company(
        _client(),
        name=name,
        sector=sector,
        city=city,
        site=site,
        stage=stage,
        owner=owner,
        estimated_value=estimated_value,
        next_action_date=next_action_date,
        next_message=next_message,
        next_touch_date=next_touch_date,
        archived_at=archived_at,
    )


@mcp.tool()
def update_company(
    company_id: str,
    name: str | None = None,
    sector: str | None = None,
    city: str | None = None,
    site: str | None = None,
    stage: str | None = None,
    owner: str | None = None,
    estimated_value: float | None = None,
    next_action_date: str | None = None,
    next_message: str | None = None,
    next_touch_date: str | None = None,
    archived_at: str | None = None,
) -> dict[str, Any]:
    """Update canonical company fields and synchronize linked contacts. Use empty string for dates/next_message/archived_at to clear; next_message max 2000 chars."""
    require_scope("leads:write")
    return service.update_company(
        _client(),
        company_id=company_id,
        name=name,
        sector=sector,
        city=city,
        site=site,
        stage=stage,
        owner=owner,
        estimated_value=estimated_value,
        next_action_date=next_action_date,
        next_message=next_message,
        next_touch_date=next_touch_date,
        archived_at=archived_at,
    )


@mcp.tool()
def add_company_contact(
    company_id: str,
    name: str,
    title: str | None = None,
    decision_role: str = "other",
    email: str | None = None,
    phone: str | None = None,
    linkedin: str | None = None,
    site: str | None = None,
    website: str | None = None,
    aniversario: str | None = None,
    notes: str | None = None,
    tags: list[str] | None = None,
    source: str = "other",
) -> dict[str, Any]:
    """Add a contact to a company. decision_role: decision_maker, influencer, user, other. linkedin is normalized; site/website/aniversario are stored in contact_info."""
    require_scope("leads:write")
    return service.add_company_contact(
        _client(),
        company_id=company_id,
        name=name,
        title=title,
        decision_role=decision_role,
        email=email,
        phone=phone,
        linkedin=linkedin,
        site=site,
        website=website,
        aniversario=aniversario,
        notes=notes,
        tags=tags,
        source=source,
    )


@mcp.tool()
def update_company_contact(
    company_id: str,
    contact_id: str,
    name: str | None = None,
    title: str | None = None,
    decision_role: str | None = None,
    email: str | None = None,
    phone: str | None = None,
    linkedin: str | None = None,
    site: str | None = None,
    website: str | None = None,
    aniversario: str | None = None,
    notes: str | None = None,
    tags: list[str] | None = None,
) -> dict[str, Any]:
    """Update contact fields/decision role inside a company; company negotiation fields are inherited from the company."""
    require_scope("leads:write")
    return service.update_company_contact(
        _client(),
        company_id=company_id,
        contact_id=contact_id,
        name=name,
        title=title,
        decision_role=decision_role,
        email=email,
        phone=phone,
        linkedin=linkedin,
        site=site,
        website=website,
        aniversario=aniversario,
        notes=notes,
        tags=tags,
    )


@mcp.tool()
def add_company_touch(
    company_id: str,
    channel: str,
    text: str,
    contact_id: str | None = None,
    date: str | None = None,
    summary: str | None = None,
) -> dict[str, Any]:
    """Add a timeline touch to a company (optionally linked to a contact). channel: linkedin, linkedin_inmail, email, whatsapp, phone, meeting. Author is derived from the API key user."""
    require_scope("leads:write")
    return service.add_company_touch(
        _client(),
        company_id=company_id,
        channel=channel,
        text=text,
        contact_id=contact_id,
        date=date,
        summary=summary,
    )


@mcp.tool()
def list_team_users() -> dict[str, Any]:
    """List team usernames/responsible names that can be assigned to leads."""
    require_scope("leads:read")
    return service.list_team_users(_client())


@mcp.tool()
def get_lead_stats() -> dict[str, Any]:
    """Return aggregate lead statistics (totals by stage/source/priority, average score, total value)."""
    require_scope("leads:read")
    return service.get_lead_stats(_client())


@mcp.tool()
def list_lead_options() -> dict[str, Any]:
    """Return valid stages, sources, interaction types and field hints for the lead tools."""
    return service.list_lead_options()


def detect_client_tag(ctx: Context) -> str | None:
    """Identify Claude/Gemini/other MCP clients from initialize clientInfo."""
    try:
        params = ctx.session.client_params
        data = params.model_dump(by_alias=True) if hasattr(params, "model_dump") else {}
        info = data.get("clientInfo") or data.get("client_info") or {}
        name = str(info.get("name") or "").strip()
    except Exception:
        name = ""
    lowered = name.lower()
    if "claude" in lowered:
        return "Claude"
    if "gemini" in lowered:
        return "Gemini"
    if "chatgpt" in lowered or "openai" in lowered:
        return "ChatGPT"
    return None


def require_scope(scope: str) -> None:
    scopes = get_acting_scopes()
    if scope not in scopes:
        raise PermissionError(f"API key does not have the required scope: {scope}")


class BearerAuthMiddleware:
    """Require an individual API key Bearer token on every HTTP request."""

    def __init__(
        self,
        app,
        client: AntLeadsClient,
    ):
        self.app = app
        self.client = client

    async def _is_valid(self, provided: str):
        if not provided:
            return False, 401, "Missing Authorization Bearer token.", None, None, None
        try:
            info = await asyncio.to_thread(self.client.verify_mcp_key, provided)
            return (
                True,
                200,
                "",
                (info.get("username") or None),
                (info.get("name") or None),
                info.get("scopes") or ["leads:read", "leads:write"],
            )
        except AntLeadsError as exc:
            status = exc.status_code if exc.status_code in (401, 403, 429) else 503
            message = str(exc)
            if ":" in message:
                message = message.split(":", 1)[1].strip()
            return False, status, message, None, None, None

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            headers = {
                key.decode("latin-1").lower(): value.decode("latin-1")
                for key, value in scope.get("headers", [])
            }
            header = headers.get("authorization", "")
            provided = header[7:].strip() if header.lower().startswith("bearer ") else ""
            valid, status, detail, username, tag, scopes = await self._is_valid(provided)
            if not valid:
                response_headers = {"WWW-Authenticate": "Bearer"}
                if status == 429:
                    response_headers["Retry-After"] = "60"
                response = JSONResponse(
                    {
                        "error": "unauthorized" if status != 429 else "rate_limited",
                        "detail": detail,
                    },
                    status_code=status,
                    headers=response_headers,
                )
                await response(scope, receive, send)
                return
            user_token = acting_user.set(username) if username else None
            tag_token = acting_tag.set(tag) if tag else None
            scope_token = acting_scopes.set(scopes) if scopes else None
            try:
                await self.app(scope, receive, send)
            finally:
                if user_token is not None:
                    acting_user.reset(user_token)
                if tag_token is not None:
                    acting_tag.reset(tag_token)
                if scope_token is not None:
                    acting_scopes.reset(scope_token)
            return
        await self.app(scope, receive, send)


def create_http_app(client: AntLeadsClient):
    """Build the Streamable HTTP ASGI app protected by individual Bearer API keys."""
    inner_app = mcp.streamable_http_app(streamable_http_path="/mcp", host="0.0.0.0")
    return BearerAuthMiddleware(inner_app, client)


def main() -> None:
    transport = os.environ.get("MCP_TRANSPORT", "streamable-http")
    if transport == "stdio":
        mcp.run(transport="stdio")
        return
    host = os.environ.get("MCP_HOST", "0.0.0.0")
    port = int(os.environ.get("MCP_PORT", "8001"))
    app = create_http_app(AntLeadsClient())
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
