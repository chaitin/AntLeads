"""Minimal uPlay Leads REST client used by the MCP server."""

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


class AntLeadsError(RuntimeError):
    """Raised when the uPlay Leads API returns an error."""

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


class AntLeadsClient:
    """Small synchronous REST client for the lead API."""

    def __init__(self, base_url: str | None = None, api_key: str | None = None):
        self.base_url = (
            base_url or os.environ.get("ANTLEADS_API_URL") or "http://127.0.0.1:8000"
        ).rstrip("/")
        if api_key is not None:
            self.api_key = api_key
        elif os.environ.get("ANTLEADS_API_KEY_FILE"):
            path = Path(os.environ["ANTLEADS_API_KEY_FILE"])
            if not path.is_file():
                raise RuntimeError(f"ANTLEADS_API_KEY_FILE file is missing or unreadable: {path}")
            value = path.read_text(encoding="utf-8").strip()
            if not value:
                raise RuntimeError(f"ANTLEADS_API_KEY_FILE file is empty: {path}")
            self.api_key = value
        elif os.environ.get("ANTLEADS_API_KEY"):
            app_env = os.environ.get("APP_ENV", "").strip().lower()
            if app_env in {"production", "prod"}:
                raise RuntimeError(
                    "ANTLEADS_API_KEY must be provided through ANTLEADS_API_KEY_FILE in production"
                )
            self.api_key = os.environ["ANTLEADS_API_KEY"]
        else:
            self.api_key = ""

    def _request(
        self, method: str, path: str, payload: dict | None = None, params: dict | None = None
    ) -> Any:
        url = f"{self.base_url}/api/v1{path}"
        if params:
            filtered = {key: value for key, value in params.items() if value is not None}
            if filtered:
                url = f"{url}?{urllib.parse.urlencode(filtered)}"
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {
            "Accept": "application/json",
            "User-Agent": "antleads-mcp/0.1",
        }
        if data is not None:
            headers["Content-Type"] = "application/json"
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        request = urllib.request.Request(url, data=data, method=method.upper(), headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                raw = response.read()
                if not raw:
                    return None
                return json.loads(raw.decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            detail = raw.decode("utf-8", errors="replace")
            try:
                parsed = json.loads(detail)
                detail = parsed.get("detail", detail)
            except json.JSONDecodeError:
                pass
            raise AntLeadsError(
                f"uPlay Leads API error ({exc.code}): {detail}", status_code=exc.code
            ) from exc
        except urllib.error.URLError as exc:
            raise AntLeadsError(
                f"Could not reach uPlay Leads API at {self.base_url}: {exc.reason}"
            ) from exc

    def list_leads(
        self,
        search: str | None = None,
        stage: str | None = None,
        source: str | None = None,
        owner: str | None = None,
        limit: int = 50,
    ) -> dict:
        page_size = 500
        response = self._request(
            "GET",
            "/leads/",
            params={
                "page": 1,
                "page_size": page_size,
                "search": search,
                "stage": stage,
                "source": source,
            },
        )
        leads = response.get("leads", [])
        if owner:
            needle = owner.strip().lower()
            leads = [lead for lead in leads if (lead.get("owner") or "").strip().lower() == needle]
        if search:
            needle = search.strip().lower()
            leads = [
                lead
                for lead in leads
                if any(
                    needle in (value or "").lower()
                    for value in (
                        lead.get("name"),
                        (lead.get("contact_info") or {}).get("company"),
                        (lead.get("contact_info") or {}).get("email"),
                    )
                )
            ]
        total = len(leads)
        limit = max(1, min(int(limit or 50), 500))
        summary_fields = (
            "id",
            "company_id",
            "decision_role",
            "name",
            "source",
            "stage",
            "score",
            "estimated_value",
            "owner",
            "next_action_date",
            "next_message",
            "tags",
            "contact_info",
            "created_at",
        )
        summaries = [
            {
                **{field: lead.get(field) for field in summary_fields},
                "contact_info": {
                    key: (lead.get("contact_info") or {}).get(key)
                    for key in (
                        "email",
                        "phone",
                        "company",
                        "title",
                        "sector",
                        "city",
                        "linkedin",
                        "site",
                        "aniversario",
                    )
                    if (lead.get("contact_info") or {}).get(key)
                },
                "interaction_count": len(lead.get("interactions") or []),
            }
            for lead in leads[:limit]
        ]
        return {"total": total, "returned": len(summaries), "leads": summaries}

    def get_lead(self, lead_id: str) -> dict:
        return self._request("GET", f"/leads/{urllib.parse.quote(lead_id)}")

    def create_lead(self, payload: dict) -> dict:
        return self._request("POST", "/leads/", payload=payload)

    def update_lead(self, lead_id: str, updates: dict) -> dict:
        return self._request("PATCH", f"/leads/{urllib.parse.quote(lead_id)}", payload=updates)

    def add_interaction(
        self,
        lead_id: str,
        interaction_type: str,
        text: str,
        date: str | None = None,
        summary: str | None = None,
        author: str | None = None,
    ) -> dict:
        payload: dict[str, Any] = {"type": interaction_type, "text": text}
        if date:
            payload["date"] = date
        if summary is not None:
            payload["summary"] = summary
        if author:
            payload["author"] = author
        return self._request(
            "POST", f"/leads/{urllib.parse.quote(lead_id)}/interactions", payload=payload
        )

    def list_companies(self) -> dict:
        return self._request("GET", "/companies")

    def get_company(self, company_id: str) -> dict:
        return self._request("GET", f"/companies/{urllib.parse.quote(company_id)}")

    def create_company(self, payload: dict) -> dict:
        return self._request("POST", "/companies", payload=payload)

    def update_company(self, company_id: str, updates: dict) -> dict:
        return self._request(
            "PATCH", f"/companies/{urllib.parse.quote(company_id)}", payload=updates
        )

    def add_company_contact(self, company_id: str, payload: dict) -> dict:
        return self._request(
            "POST", f"/companies/{urllib.parse.quote(company_id)}/contacts", payload=payload
        )

    def update_company_contact(self, company_id: str, contact_id: str, updates: dict) -> dict:
        return self._request(
            "PATCH",
            f"/companies/{urllib.parse.quote(company_id)}/contacts/{urllib.parse.quote(contact_id)}",
            payload=updates,
        )

    def add_company_touch(self, company_id: str, payload: dict) -> dict:
        return self._request(
            "POST", f"/companies/{urllib.parse.quote(company_id)}/touches", payload=payload
        )

    def delete_lead(self, lead_id: str) -> None:
        self._request("DELETE", f"/leads/{urllib.parse.quote(lead_id)}")

    def list_team_users(self) -> dict:
        return self._request("GET", "/team/users")

    def get_stats(self) -> dict:
        return self._request("GET", "/leads/stats/overview")

    def verify_mcp_key(self, token: str) -> dict:
        return self._request("POST", "/mcp/verify", payload={"token": token})
