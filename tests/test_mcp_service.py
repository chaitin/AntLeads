"""Tests for the MCP tool service layer (using a fake API client)."""

import pytest

from apps.mcp import service


class FakeClient:
    def __init__(self, lead=None):
        self.lead = lead or {
            "id": "lead-1",
            "name": "Ana",
            "contact_info": {"email": "ana@example.com", "company": "Acme"},
        }
        self.created = None
        self.updated = None
        self.interaction = None
        self.deleted = None

    def create_lead(self, payload):
        self.created = payload
        return {"id": "new-1", **payload}

    def get_lead(self, lead_id):
        return self.lead

    def update_lead(self, lead_id, updates):
        self.updated = (lead_id, updates)
        return {**self.lead, **updates}

    def add_interaction(self, lead_id, interaction_type, text, date=None, summary=None):
        self.interaction = (lead_id, interaction_type, text, date)
        self.interaction_summary = summary
        result = {"type": interaction_type, "text": text, "date": date or "2026-12-20"}
        if summary is not None:
            result["summary"] = summary
        return result

    def delete_lead(self, lead_id):
        self.deleted = lead_id

    def list_team_users(self):
        return {"users": ["Rayol"]}

    def get_stats(self):
        return {"total_leads": 1}

    def list_leads(self, **kwargs):
        return {"total": 0, "returned": 0, "leads": [], "filters": kwargs}


def test_create_lead_builds_payload_and_validates():
    client = FakeClient()
    result = service.create_lead(
        client,
        name="  Marina  ",
        source="event",
        stage="proposal",
        score=80,
        estimated_value=1000,
        email="marina@example.com",
        company="Acme",
        tags=["Enterprise"],
    )
    assert result["lead"]["name"] == "Marina"
    assert client.created["contact_info"] == {
        "email": "marina@example.com",
        "company": "Acme",
    }
    assert client.created["tags"] == ["Enterprise"]
    with pytest.raises(ValueError):
        service.create_lead(client, name="")
    with pytest.raises(ValueError):
        service.create_lead(client, name="X", stage="archived")
    with pytest.raises(ValueError):
        service.create_lead(client, name="X", score=101)


def test_update_lead_merges_contact_info_and_rejects_empty_update():
    client = FakeClient()
    result = service.update_lead(client, "lead-1", city="Curitiba", score=90)
    assert result["lead"]["contact_info"]["email"] == "ana@example.com"
    assert result["lead"]["contact_info"]["company"] == "Acme"
    assert result["lead"]["contact_info"]["city"] == "Curitiba"
    assert client.updated[1]["score"] == 90
    with pytest.raises(ValueError):
        service.update_lead(client, "lead-1")


def test_add_interaction_validates_type_and_text():
    client = FakeClient()
    result = service.add_lead_interaction(client, "lead-1", "call", "  Follow up  ")
    assert result["interaction"]["text"] == "Follow up"
    assert client.interaction == ("lead-1", "call", "Follow up", None)
    with pytest.raises(ValueError):
        service.add_lead_interaction(client, "lead-1", "fax", "text")
    with pytest.raises(ValueError):
        service.add_lead_interaction(client, "lead-1", "call", "   ")


def test_list_leads_validates_choices_and_list_options():
    client = FakeClient()
    assert service.list_leads(client)["total"] == 0
    with pytest.raises(ValueError):
        service.list_leads(client, stage="archived")
    options = service.list_lead_options()
    assert "lost" in options["stages"]
    assert "archived" not in options["stages"]
    assert "linkedin" in options["sources"]


def test_delete_lead_and_team_users_and_acting_user_owner():
    from apps.mcp.context import acting_user

    client = FakeClient()
    result = service.delete_lead(client, "lead-1")
    assert result == {"deleted": True, "lead_id": "lead-1"}
    assert client.deleted == "lead-1"
    assert service.list_team_users(client) == {"users": ["Rayol"]}

    token = acting_user.set("agente-vendas")
    try:
        service.create_lead(client, name="Lead do Agente", source="linkedin")
    finally:
        acting_user.reset(token)
    assert client.created["owner"] == "agente-vendas"


def test_create_lead_adds_agent_tag_without_duplicates():
    client = FakeClient()
    service.create_lead(client, name="Tagged", tags=["teste"], agent_tag="Claude")
    assert client.created["tags"] == ["teste", "Claude"]
    service.create_lead(client, name="Tagged Again", tags=["Claude"], agent_tag="Claude")
    assert client.created["tags"] == ["Claude"]


def test_mcp_create_update_get_and_touch_fields():
    client = FakeClient(
        lead={
            "id": "lead-1",
            "name": "Ana",
            "contact_info": {"email": "ana@example.com"},
            "next_message": "Old message",
            "interactions": [
                {"type": "linkedin", "date": "2026-12-20", "summary": "Oi", "text": "Oi"}
            ],
        }
    )
    service.create_lead(
        client,
        name="Ana",
        source="linkedin",
        linkedin="linkedin.com/in/ana",
        site="https://acme.shop",
        aniversario="16 de outubro",
        proximaMensagem="Enviar proposta",
        touches=[
            {
                "canal": "linkedin_inmail",
                "data": "2026-12-21",
                "resumo": "InMail",
                "texto": "Mensagem inicial",
            }
        ],
    )
    assert client.created["contact_info"]["linkedin"] == "https://www.linkedin.com/in/ana"
    assert client.created["contact_info"]["site"] == "https://acme.shop"
    assert client.created["contact_info"]["aniversario"] == "16 de outubro"
    assert client.created["contact_info"]["linkedin"].startswith("https://www.linkedin.com/")
    assert client.created["next_message"] == "Enviar proposta"
    assert client.created["touches"][0] == {
        "type": "linkedin_inmail",
        "date": "2026-12-21",
        "summary": "InMail",
        "text": "Mensagem inicial",
    }

    service.update_lead(
        client,
        "lead-1",
        linkedin="www.linkedin.com/in/ana-updated",
        aniversario="16 de outubro",
        proximaMensagem="Follow up",
        touches=[{"canal": "phone", "resumo": "Ligação", "texto": "Chamada"}],
    )
    assert (
        client.updated[1]["contact_info"]["linkedin"] == "https://www.linkedin.com/in/ana-updated"
    )
    assert client.updated[1]["contact_info"]["aniversario"] == "16 de outubro"
    assert client.updated[1]["next_message"] == "Follow up"
    assert client.updated[1]["touches"][0]["type"] == "phone"

    detail = service.get_lead(client, "lead-1")
    assert detail["touches"] == detail["interactions"]
    assert detail["proximaMensagem"] == "Old message"
    with pytest.raises(ValueError):
        service.update_lead(client, "lead-1", proximaMensagem="x" * 2001)

    result = service.add_lead_interaction(
        client, "lead-1", "linkedin_inmail", "Mensagem completa", summary="Resumo"
    )
    assert result["interaction"]["summary"] == "Resumo"
    assert client.interaction_summary == "Resumo"
    with pytest.raises(ValueError):
        service.create_lead(client, name="X", touches=[{"canal": "fax", "texto": "x"}])


def test_mcp_create_and_update_write_linkedin_and_website_links():
    client = FakeClient()
    service.create_lead(
        client,
        name="Site Lead",
        linkedin="linkedin.com/in/site-lead",
        website="https://site.example.com",
    )
    assert client.created["contact_info"]["linkedin"] == "https://www.linkedin.com/in/site-lead"
    assert client.created["contact_info"]["website"] == "https://site.example.com"

    service.update_lead(
        client,
        "lead-1",
        linkedin="www.linkedin.com/in/site-lead-updated",
        website="https://updated.example.com",
        site="https://updated.example.com",
    )
    updated_contact = client.updated[1]["contact_info"]
    assert updated_contact["linkedin"] == "https://www.linkedin.com/in/site-lead-updated"
    assert updated_contact["website"] == "https://updated.example.com"
    assert updated_contact["site"] == "https://updated.example.com"


def test_mcp_tool_scope_enforcement():
    from apps.mcp.context import acting_scopes
    from apps.mcp.server import require_scope

    token = acting_scopes.set(["leads:read"])
    try:
        require_scope("leads:read")
        try:
            require_scope("leads:write")
            raise AssertionError("expected permission error")
        except PermissionError as exc:
            assert "leads:write" in str(exc)
    finally:
        acting_scopes.reset(token)


def test_mcp_client_reads_key_file_and_rejects_direct_env_in_production(tmp_path, monkeypatch):
    from apps.mcp.client import AntLeadsClient

    for name in ["ANTLEADS_API_KEY", "ANTLEADS_API_KEY_FILE", "ANTLEADS_API_URL", "APP_ENV"]:
        monkeypatch.delenv(name, raising=False)
    key_file = tmp_path / "mcp_api_key"
    key_file.write_text("file-based-test-key\n")
    monkeypatch.setenv("ANTLEADS_API_KEY_FILE", str(key_file))
    assert AntLeadsClient().api_key == "file-based-test-key"

    monkeypatch.delenv("ANTLEADS_API_KEY_FILE")
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("ANTLEADS_API_KEY", "direct-env-test-key")
    with pytest.raises(RuntimeError, match="ANTLEADS_API_KEY_FILE"):
        AntLeadsClient()

    monkeypatch.delenv("ANTLEADS_API_KEY")
    monkeypatch.setenv("ANTLEADS_API_KEY_FILE", str(tmp_path / "missing"))
    with pytest.raises(RuntimeError, match="missing or unreadable"):
        AntLeadsClient()
