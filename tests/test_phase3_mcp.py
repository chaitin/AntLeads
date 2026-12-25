"""Tests for Phase 3 MCP company/contact/touch tools and compatibility author."""

import pytest

from apps.mcp import service


class FakeCompanyClient:
    def __init__(self):
        self.created = None
        self.updated = None
        self.contact = None
        self.contact_updated = None
        self.touch = None
        self.interaction = None

    def create_company(self, payload):
        self.created = payload
        return {"id": "c1", **payload}

    def update_company(self, company_id, updates):
        self.updated = (company_id, updates)
        return {"id": company_id, **updates}

    def list_companies(self):
        return {"companies": []}

    def get_company(self, company_id):
        return {
            "company": {"id": company_id, "name": "Tirolez"},
            "contacts": [],
            "timeline": [{"id": "t1", "date": "2026-12-22", "author": "rayol"}],
        }

    def add_company_contact(self, company_id, payload):
        self.contact = (company_id, payload)
        return {"id": "lead1", **payload}

    def update_company_contact(self, company_id, contact_id, updates):
        self.contact_updated = (company_id, contact_id, updates)
        return {"id": contact_id, **updates}

    def add_company_touch(self, company_id, payload):
        self.touch = (company_id, payload)
        return {"id": "touch1", **payload}

    def add_interaction(
        self, lead_id, interaction_type, text, date=None, summary=None, author=None
    ):
        self.interaction = (lead_id, interaction_type, text, date, author)
        return {"id": "i1", "type": interaction_type, "text": text}


def test_mcp_company_crud_validation_and_author_defaults():
    from apps.mcp.context import acting_user

    client = FakeCompanyClient()
    token = acting_user.set("rayol")
    try:
        created = service.create_company(
            client,
            name=" Tirolez ",
            stage="proposal",
            estimated_value=50000,
            next_action_date="2026-12-31",
            next_message="Proposta",
        )
        assert created["company"]["name"] == "Tirolez"
        assert client.created["owner"] == "rayol"
        assert client.created["next_action_date"] == "2026-12-31"

        updated = service.update_company(
            client,
            "c1",
            next_touch_date="",
            archived_at="2026-12-22",
            next_message="",
        )
        assert updated["company"]["id"] == "c1"
        assert client.updated[1]["next_touch_date"] == ""
        assert client.updated[1]["next_message"] == ""
        assert client.updated[1]["archived_at"] == "2026-12-22"

        contact = service.add_company_contact(
            client,
            "c1",
            name="Marcel",
            decision_role="decision_maker",
            linkedin="linkedin.com/in/marcel",
        )
        assert contact["contact"]["decision_role"] == "decision_maker"
        assert client.contact[1]["linkedin"] == "https://www.linkedin.com/in/marcel"

        changed = service.update_company_contact(
            client, "c1", "lead1", decision_role="influencer", title="Diretor"
        )
        assert changed["contact"]["decision_role"] == "influencer"
        assert client.contact_updated[2]["title"] == "Diretor"

        touch = service.add_company_touch(
            client,
            "c1",
            "whatsapp",
            "Retorno",
            contact_id="lead1",
            date="2026-12-22",
            summary="Ligação",
        )
        assert touch["touch"]["channel"] == "whatsapp"
        assert client.touch[1]["author"] == "rayol"
        assert client.touch[1]["contact_id"] == "lead1"

        interaction = service.add_lead_interaction(client, "lead1", "email", "Oi")
        assert client.interaction[4] == "rayol"
        assert interaction["interaction"]["type"] == "email"

        detail = service.get_company(client, "c1")
        assert detail["touches"] == detail["timeline"]
    finally:
        acting_user.reset(token)

    with pytest.raises(ValueError):
        service.create_company(client, name="X", next_message="a" * 2001)
    with pytest.raises(ValueError):
        service.create_company(client, name="X", next_touch_date="2026/12/31")
    with pytest.raises(ValueError):
        service.update_company(client, "c1")
    with pytest.raises(ValueError):
        service.add_company_contact(client, "c1", name="X", decision_role="boss")
    with pytest.raises(ValueError):
        service.add_company_touch(client, "c1", "fax", "x")
    with pytest.raises(ValueError):
        service.add_company_touch(client, "c1", "email", "   ")
    options = service.list_lead_options()
    assert "decision_maker" in options["decision_roles"]
    assert "meeting" in options["touch_channels"]
