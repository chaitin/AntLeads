"""Lead export/import parsing, validation and import helpers."""

import csv
import io
import json
import re
import unicodedata
from datetime import datetime
from typing import Any

from packages.core.models.lead import ContactInfo as CoreContactInfo
from packages.core.models.lead import DecisionRole, Lead as CoreLead
from packages.core.models.lead import LeadSource as CoreLeadSource
from packages.core.models.lead import normalize_linkedin_url
from packages.ml.lead_scoring import priority_for_score, score_lead

MAX_IMPORT_ROWS = 5000
MAX_IMPORT_BYTES = 10 * 1024 * 1024
ALLOWED_STAGE_LABELS = [
    ("new", "Novo"),
    ("contacted", "Contatado"),
    ("qualified", "Qualificado"),
    ("proposal", "Proposta"),
    ("won", "Ganho"),
    ("lost", "Perdido"),
]
EXTRA_STAGE_ALIASES = {"arquivado": "lost"}

SOURCE_LABELS = {
    "web_form": "Formulário web",
    "referral": "Indicação",
    "event": "Evento",
    "google_ads": "Google Ads",
    "linkedin": "LinkedIn",
    "landing_page": "Landing page",
    "meta_ads": "Meta Ads",
    "tiktok_ads": "TikTok Ads",
    "import": "Importação",
    "direct": "Direto",
    "other": "Outro",
}

INTERACTION_LABELS = {
    "call": "Ligação",
    "email": "E-mail",
    "whatsapp": "WhatsApp",
    "linkedin": "LinkedIn",
    "meeting": "Reunião",
    "note": "Nota",
}

EXPORT_FIELDS = [
    ("id", "ID"),
    ("name", "Nome"),
    ("title", "Cargo"),
    ("company", "Empresa"),
    ("sector", "Setor"),
    ("city", "Cidade"),
    ("email", "E-mail"),
    ("phone", "Telefone"),
    ("linkedin", "LinkedIn"),
    ("site", "Site"),
    ("aniversario", "Aniversário"),
    ("next_message", "Próxima mensagem"),
    ("next_touch_date", "Próximo toque"),
    ("decision_role", "Papel na decisão"),
    ("conexao_sem_mensagem", "Conexão sem mensagem"),
    ("source", "Origem"),
    ("stage", "Etapa"),
    ("score", "Pontuação"),
    ("value", "Valor"),
    ("next_action_date", "Próxima ação"),
    ("owner", "Responsável"),
    ("tags", "Tags"),
    ("notes", "Notas"),
    ("created_at", "Data de criação"),
    ("interactions", "Interações"),
]
EXPORT_FIELD_LABELS = dict(EXPORT_FIELDS)
CSV_FIELDS = [key for key, _ in EXPORT_FIELDS if key != "interactions"]

FIELD_ALIASES = {
    "id": ["id"],
    "name": ["nome", "name", "lead"],
    "title": ["cargo", "title", "jobtitle"],
    "company": ["empresa", "company"],
    "sector": ["setor", "sector", "segmento"],
    "city": ["cidade", "city"],
    "email": ["email", "mail", "e-mail"],
    "phone": ["telefone", "phone", "tel", "fone", "celular"],
    "source": ["origem", "source"],
    "stage": ["etapa", "stage", "estagio"],
    "score": ["pontuacao", "score"],
    "value": ["valor", "value", "valorestimado"],
    "next_action_date": ["proximaacao", "nextaction", "proxima"],
    "linkedin": ["linkedin", "linkedinurl", "linkedinprofile"],
    "site": ["site", "website", "siteempresa", "websiteempresa"],
    "aniversario": ["aniversario", "birthday", "nascimento"],
    "next_message": ["proximamensagem", "nextmessage", "next_message", "proximamensagem"],
    "next_touch_date": ["proximotoque", "nexttouch", "nexttouchdate", "next_touch_date"],
    "decision_role": ["decisionrole", "papel", "papel na decisao", "papelnadecisao", "funcao"],
    "conexao_sem_mensagem": [
        "conexaosemmensagem",
        "conexao_sem_mensagem",
        "conexaosms",
    ],
    "owner": ["responsavel", "owner", "resp"],
    "tags": ["tags", "etiquetas"],
    "notes": ["notas", "notes", "observacoes"],
    "created_at": ["datadecriacao", "datacriacao", "criadoem", "createdat"],
    "interactions": ["interacoes", "interactions", "historico"],
}

IMPORT_FIELD_KEYS = [
    "name",
    "email",
    "phone",
    "title",
    "company",
    "sector",
    "city",
    "linkedin",
    "site",
    "aniversario",
    "next_message",
    "next_touch_date",
    "decision_role",
    "conexao_sem_mensagem",
    "source",
    "stage",
    "score",
    "value",
    "next_action_date",
    "owner",
    "tags",
    "notes",
    "created_at",
    "interactions",
]

DUPLICATE_MODES = {"ignore", "update_empty", "overwrite"}


def strip_accents(value: str) -> str:
    """Remove accents from text."""
    normalized = unicodedata.normalize("NFKD", value)
    return "".join(char for char in normalized if not unicodedata.combining(char))


def normalize_key(value: Any) -> str:
    """Normalize headers and labels for accent/case/punctuation-insensitive matching."""
    text = strip_accents(str(value or "")).lower()
    return re.sub(r"[^a-z0-9]", "", text)


_HEADER_LOOKUP = {}
for _field, _aliases in FIELD_ALIASES.items():
    for _alias in _aliases:
        _HEADER_LOOKUP[normalize_key(_alias)] = _field
for _field, _label in EXPORT_FIELDS:
    _HEADER_LOOKUP[normalize_key(_label)] = _field

_SOURCE_INPUT = {normalize_key(label): key for key, label in SOURCE_LABELS.items()}
_SOURCE_INPUT.update({normalize_key(key): key for key in SOURCE_LABELS})

_STAGE_INPUT = {normalize_key(label): key for key, label in ALLOWED_STAGE_LABELS}
_STAGE_INPUT.update({normalize_key(key): key for key, _ in ALLOWED_STAGE_LABELS})
_STAGE_INPUT.update({normalize_key(alias): target for alias, target in EXTRA_STAGE_ALIASES.items()})

_INTERACTION_INPUT = {normalize_key(label): key for key, label in INTERACTION_LABELS.items()}
_INTERACTION_INPUT.update({normalize_key(key): key for key in INTERACTION_LABELS})
_DECISION_ROLE_INPUT = {
    normalize_key(key): key for key in ("decision_maker", "influencer", "user", "other")
}
_DECISION_ROLE_INPUT.update(
    {
        "decisionmaker": "decision_maker",
        "decisor": "decision_maker",
        "tomadadedecisao": "decision_maker",
        "influenciador": "influencer",
        "usuario": "user",
        "outro": "other",
    }
)


def detect_delimiter(sample: str) -> str:
    """Detect the CSV delimiter from a sample."""
    try:
        return csv.Sniffer().sniff(sample, delimiters=";,\t").delimiter
    except csv.Error:
        counts = {delimiter: sample.count(delimiter) for delimiter in ";,\t"}
        return max(counts, key=counts.get) if max(counts.values()) > 0 else ";"


def parse_csv_bytes(data: bytes) -> dict:
    """Parse CSV bytes into headers and raw row dictionaries."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("O arquivo CSV deve estar codificado em UTF-8.") from exc

    lines = text.splitlines()
    sample = "\n".join(lines[:5])
    delimiter = detect_delimiter(sample) if sample else ";"
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    parsed_rows = list(reader)
    if not parsed_rows:
        return {"headers": [], "rows": [], "delimiter": delimiter}

    headers = [cell.strip() for cell in parsed_rows[0]]
    rows = []
    for index, cells in enumerate(parsed_rows[1:], start=1):
        if not any(cell.strip() for cell in cells):
            continue
        row = {}
        for column_index, header in enumerate(headers):
            if not header:
                continue
            row[header] = cells[column_index].strip() if column_index < len(cells) else ""
        row["_row_number"] = index + 1
        rows.append(row)
    return {"headers": headers, "rows": rows, "delimiter": delimiter}


def suggest_mapping(headers: list[str]) -> tuple[dict[str, str | None], list[str]]:
    """Suggest field -> header mapping; return mapping and unrecognized headers."""
    mapping: dict[str, str | None] = {field: None for field in IMPORT_FIELD_KEYS}
    used_headers: set[str] = set()
    unrecognized: list[str] = []
    for header in headers:
        field = _HEADER_LOOKUP.get(normalize_key(header))
        if field and mapping.get(field) is None:
            mapping[field] = header
            used_headers.add(header)
        elif field and mapping.get(field) is not None:
            unrecognized.append(header)
        else:
            unrecognized.append(header)
    return mapping, unrecognized


def apply_mapping(rows: list[dict], mapping: dict[str, str | None]) -> list[dict]:
    """Map raw rows by header mapping into canonical field dictionaries."""
    mapped_rows = []
    for row in rows:
        mapped = {"_row_number": row.get("_row_number")}
        for field, header in mapping.items():
            if header and header in row:
                mapped[field] = row.get(header)
        mapped_rows.append(mapped)
    return mapped_rows


def parse_json_bytes(data: bytes) -> tuple[list[dict], dict | None]:
    """Parse a JSON export/import file into canonical rows."""
    try:
        text = data.decode("utf-8-sig")
        payload = json.loads(text)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(
            "O arquivo JSON é inválido. Verifique a sintaxe e tente novamente."
        ) from exc

    metadata = None
    if isinstance(payload, dict):
        metadata = payload
        leads = payload.get("leads")
        if not isinstance(leads, list):
            raise ValueError("O JSON deve conter uma lista de leads no campo 'leads'.")
    elif isinstance(payload, list):
        leads = payload
    else:
        raise ValueError("O JSON deve ser uma lista de leads ou um objeto com a lista em 'leads'.")

    rows = []
    for index, item in enumerate(leads, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"O item {index} do JSON não é um objeto de lead.")
        row = {"_row_number": index}
        for raw_key, value in item.items():
            field = _HEADER_LOOKUP.get(normalize_key(raw_key))
            if field and field not in row:
                row[field] = value
        rows.append(row)
    return rows, metadata


def parse_interactions(raw: Any) -> tuple[list[dict], list[str]]:
    """Normalize interaction lists from JSON."""
    warnings: list[str] = []
    if raw is None or raw == "":
        return [], warnings
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return [], ["Interações ignoradas: formato inválido."]
    if not isinstance(raw, list):
        return [], ["Interações ignoradas: esperado uma lista."]

    interactions = []
    for index, item in enumerate(raw, start=1):
        if not isinstance(item, dict):
            warnings.append(f"Interação {index} ignorada: formato inválido.")
            continue
        raw_type = None
        raw_date = None
        raw_text = None
        for key, value in item.items():
            normalized = normalize_key(key)
            if normalized in {"tipo", "type"}:
                raw_type = value
            elif normalized in {"data", "date"}:
                raw_date = value
            elif normalized in {"texto", "text", "txt"}:
                raw_text = value
        interaction_type = _INTERACTION_INPUT.get(normalize_key(raw_type))
        text = str(raw_text or "").strip()
        if not interaction_type or not text:
            warnings.append(f"Interação {index} ignorada: tipo ou texto inválido.")
            continue
        try:
            interaction_date = parse_date_value(raw_date) or datetime.utcnow().date().isoformat()
        except ValueError:
            interaction_date = datetime.utcnow().date().isoformat()
            warnings.append(f"Interação {index}: data inválida, usando a data atual.")
        interactions.append({"type": interaction_type, "date": interaction_date, "text": text})
    return interactions, warnings


def parse_date_value(raw: Any) -> str | None:
    """Parse YYYY-MM-DD or DD/MM/YYYY into an ISO date string."""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    raise ValueError("invalid date")


def parse_datetime_value(raw: Any) -> str | None:
    """Parse a creation date or ISO datetime into an ISO datetime string."""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    date_only = parse_date_value(text)
    if date_only:
        return f"{date_only}T00:00:00"
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=None).isoformat()
    except ValueError as exc:
        raise ValueError("invalid datetime") from exc


def parse_decimal_value(raw: Any) -> float | None:
    """Parse numeric values accepting 12500, 12.500,00 and 12500.00."""
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    text = str(raw).strip()
    if not text:
        return None
    if not re.fullmatch(r"-?\d[\d.,\s]*", text):
        raise ValueError("invalid number")
    compact = text.replace(" ", "")
    if "," in compact:
        if compact.count(",") > 1:
            raise ValueError("invalid number")
        if "." in compact:
            compact = compact.replace(".", "")
        normalized = compact.replace(",", ".")
    elif compact.count(".") > 1:
        normalized = compact.replace(".", "")
    else:
        normalized = compact
    try:
        return float(normalized)
    except ValueError as exc:
        raise ValueError("invalid number") from exc


def parse_tags(raw: Any) -> list[str]:
    """Parse tags from a list or a comma-separated string."""
    if raw is None:
        return []
    if isinstance(raw, list):
        return [str(tag).strip() for tag in raw if str(tag).strip()]
    return [tag.strip() for tag in str(raw).split(",") if tag.strip()]


def is_valid_email(value: str) -> bool:
    return bool(re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value))


def is_valid_phone(value: str) -> bool:
    digits = re.sub(r"\D", "", value)
    return len(digits) in (10, 11)


def clean_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def duplicate_key(name: str, email: str, company: str) -> str:
    email_key = email.strip().lower()
    if email_key:
        return f"email:{email_key}"
    return f"name_company:{normalize_key(name)}:{normalize_key(company)}"


def is_empty_value(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


def lead_record_from_orm(lead_orm) -> dict:
    """Convert a LeadORM instance into the canonical record used by transfer code."""
    contact = lead_orm.contact_info or {}
    interactions = [
        {"type": interaction.type, "date": interaction.date, "text": interaction.text}
        for interaction in (lead_orm.interactions or [])
    ]
    return {
        "id": str(lead_orm.id),
        "name": lead_orm.name,
        "title": contact.get("title") or "",
        "company": contact.get("company") or "",
        "sector": contact.get("sector") or "",
        "city": contact.get("city") or "",
        "linkedin": contact.get("linkedin") or "",
        "site": contact.get("site") or "",
        "aniversario": contact.get("aniversario") or "",
        "conexao_sem_mensagem": contact.get("conexao_sem_mensagem") or "",
        "email": contact.get("email") or "",
        "phone": contact.get("phone") or "",
        "source": (
            lead_orm.source.value if hasattr(lead_orm.source, "value") else str(lead_orm.source)
        ),
        "stage": lead_orm.stage.value if hasattr(lead_orm.stage, "value") else str(lead_orm.stage),
        "score": lead_orm.score,
        "value": lead_orm.estimated_value or 0.0,
        "next_action_date": lead_orm.next_action_date,
        "next_message": lead_orm.next_message or "",
        "next_touch_date": (
            getattr(getattr(lead_orm, "__dict__", {}).get("company"), "next_touch_date", None) or ""
        ),
        "decision_role": lead_orm.decision_role or DecisionRole.OTHER.value,
        "owner": lead_orm.owner or "",
        "tags": list(lead_orm.tags or []),
        "notes": lead_orm.notes or "",
        "created_at": lead_orm.created_at,
        "interactions": interactions,
    }


def validate_rows(
    rows: list[dict],
    existing_leads: list[dict] | None = None,
    responsibles: list[str] | None = None,
    duplicate_mode: str = "ignore",
    now: datetime | None = None,
) -> dict:
    """Validate and normalize mapped import rows; pure function for testing."""
    if duplicate_mode not in DUPLICATE_MODES:
        raise ValueError("Modo de duplicados inválido.")
    existing_leads = existing_leads or []
    responsibles = responsibles or []
    now = now or datetime.utcnow()
    responsible_lookup = {normalize_key(name): name for name in responsibles}

    existing_by_key: dict[str, dict] = {}
    for lead in existing_leads:
        key = duplicate_key(lead.get("name", ""), lead.get("email", ""), lead.get("company", ""))
        existing_by_key.setdefault(key, lead)

    validated_rows = []
    summary = {"create": 0, "update": 0, "ignore": 0, "error": 0, "total": len(rows)}

    for row in rows:
        errors: list[str] = []
        warnings: list[str] = []
        row_number = row.get("_row_number")

        raw_id = clean_text(row.get("id"))
        raw_name = clean_text(row.get("name"))
        if normalize_key(raw_id) == "exemplo" or normalize_key(raw_name).startswith("exemplo"):
            validated_rows.append(
                {
                    "row_number": row_number,
                    "status": "error",
                    "action": "error",
                    "errors": ["Linha de exemplo do modelo: apague-a antes de importar."],
                    "warnings": [],
                    "values": {},
                    "provided": {},
                    "raw": row.get("_raw", row),
                }
            )
            summary["error"] += 1
            continue

        if not raw_name:
            errors.append("Nome é obrigatório.")

        raw_stage = clean_text(row.get("stage"))
        stage = _STAGE_INPUT.get(normalize_key(raw_stage)) if raw_stage else None
        if not raw_stage:
            errors.append(
                "Etapa obrigatória: use Novo, Contatado, Qualificado, Proposta, Ganho ou Perdido."
            )
        elif not stage:
            errors.append(
                f"Etapa inválida: '{raw_stage}'. Use Novo, Contatado, Qualificado, Proposta, Ganho ou Perdido."
            )
        elif normalize_key(raw_stage) == "arquivado":
            warnings.append("A etapa Arquivado foi unificada com Perdido.")

        raw_source = clean_text(row.get("source"))
        source = _SOURCE_INPUT.get(normalize_key(raw_source)) if raw_source else None
        if not raw_source:
            source = "referral"
            warnings.append("Origem vazia: usando Indicação por padrão.")
        elif not source:
            errors.append(
                f"Origem inválida: '{raw_source}'. Use Formulário web, Indicação, Evento, Google Ads, LinkedIn ou Landing page."
            )

        raw_score = row.get("score")
        score_provided = not is_empty_value(raw_score)
        score = 50
        if score_provided:
            try:
                if isinstance(raw_score, bool):
                    raise ValueError
                score_float = float(str(raw_score).strip())
                if not score_float.is_integer():
                    raise ValueError
                score = int(score_float)
                if score < 0 or score > 100:
                    raise ValueError
            except (ValueError, TypeError):
                errors.append("Pontuação inválida: use um número inteiro entre 0 e 100.")
                score = 50

        raw_value = row.get("value")
        value = 0.0
        if not is_empty_value(raw_value):
            try:
                parsed_value = parse_decimal_value(raw_value)
                value = parsed_value if parsed_value is not None else 0.0
                if value < 0:
                    errors.append("Valor inválido: não use valores negativos.")
            except ValueError:
                errors.append(
                    "Valor inválido: use um número maior ou igual a zero (ex.: 12500, 12.500,00 ou 12500.00)."
                )
                value = 0.0

        raw_next_action = row.get("next_action_date")
        next_action = None
        if not is_empty_value(raw_next_action):
            try:
                next_action = parse_date_value(raw_next_action)
            except ValueError:
                errors.append("Data de próxima ação inválida: use AAAA-MM-DD ou DD/MM/AAAA.")

        raw_created_at = row.get("created_at")
        created_at = None
        if not is_empty_value(raw_created_at):
            try:
                created_at = parse_datetime_value(raw_created_at)
            except ValueError:
                warnings.append("Data de criação inválida: usando a data da importação.")

        email = clean_text(row.get("email"))
        if email and not is_valid_email(email):
            warnings.append("E-mail com formato inválido.")

        phone = clean_text(row.get("phone"))
        if phone and not is_valid_phone(phone):
            warnings.append("Telefone inválido: informe DDD e número com 10 ou 11 dígitos.")

        raw_linkedin = clean_text(row.get("linkedin"))
        linkedin = normalize_linkedin_url(raw_linkedin) if raw_linkedin else ""
        site = clean_text(row.get("site"))
        aniversario = clean_text(row.get("aniversario"))
        raw_next_message = clean_text(row.get("next_message"))
        next_message = raw_next_message or None
        if next_message is not None and len(next_message) > 2000:
            errors.append("Próxima mensagem inválida: máximo 2000 caracteres.")
            next_message = None
        raw_next_touch = row.get("next_touch_date")
        next_touch_date = None
        if not is_empty_value(raw_next_touch):
            try:
                next_touch_date = parse_date_value(raw_next_touch)
            except ValueError:
                errors.append("Data de próximo toque inválida: use AAAA-MM-DD ou DD/MM/AAAA.")
        if next_touch_date and not clean_text(row.get("company")):
            warnings.append(
                "Próximo toque é campo da empresa e não será armazenado em lead sem empresa."
            )
        raw_decision_role = clean_text(row.get("decision_role"))
        decision_role = DecisionRole.OTHER.value
        if raw_decision_role:
            parsed_role = _DECISION_ROLE_INPUT.get(normalize_key(raw_decision_role))
            if parsed_role:
                decision_role = parsed_role
            else:
                errors.append(
                    f"Papel na decisão inválido: '{raw_decision_role}'. Use decision_maker, influencer, user ou other."
                )
        conexao_sem_mensagem = clean_text(row.get("conexao_sem_mensagem"))

        raw_owner = clean_text(row.get("owner"))
        owner = ""
        if raw_owner:
            matched = responsible_lookup.get(normalize_key(raw_owner))
            if matched:
                owner = matched
            else:
                errors.append(f"Responsável não encontrado na equipe: '{raw_owner}'.")
        elif responsibles:
            owner = responsibles[0]

        interactions, interaction_warnings = parse_interactions(row.get("interactions"))
        warnings.extend(interaction_warnings)

        if not score_provided:
            scoring_lead = CoreLead(
                name=raw_name or "Lead",
                source=CoreLeadSource(source or "referral"),
                contact_info=CoreContactInfo(
                    email=email or None,
                    phone=phone or None,
                    company=clean_text(row.get("company")) or None,
                    title=clean_text(row.get("title")) or None,
                ),
                estimated_value=value or None,
                notes=clean_text(row.get("notes")) or None,
            )
            score = score_lead(scoring_lead)

        values = {
            "id": raw_id,
            "name": raw_name,
            "title": clean_text(row.get("title")),
            "company": clean_text(row.get("company")),
            "sector": clean_text(row.get("sector")),
            "city": clean_text(row.get("city")),
            "linkedin": linkedin,
            "site": site,
            "aniversario": aniversario,
            "next_message": next_message,
            "next_touch_date": next_touch_date,
            "decision_role": decision_role,
            "conexao_sem_mensagem": conexao_sem_mensagem,
            "email": email,
            "phone": phone,
            "source": source or "referral",
            "stage": stage or "new",
            "score": score,
            "value": value,
            "next_action_date": next_action,
            "owner": owner,
            "tags": parse_tags(row.get("tags")),
            "notes": clean_text(row.get("notes")),
            "created_at": created_at,
            "interactions": interactions,
        }
        provided = {
            field: not is_empty_value(row.get(field))
            for field in (
                "name",
                "title",
                "company",
                "sector",
                "city",
                "linkedin",
                "site",
                "aniversario",
                "next_message",
                "next_touch_date",
                "decision_role",
                "conexao_sem_mensagem",
                "email",
                "phone",
                "source",
                "stage",
                "score",
                "value",
                "next_action_date",
                "owner",
                "tags",
                "notes",
            )
        }

        if errors:
            status = "error"
            action = "error"
            duplicate_id = None
        else:
            key = duplicate_key(values["name"], values["email"], values["company"])
            existing = existing_by_key.get(key)
            duplicate_id = existing.get("id") if existing else None
            if existing:
                if duplicate_mode == "ignore":
                    status = "ignore"
                    action = "ignore"
                    warnings.append("Lead duplicado: linha ignorada.")
                elif duplicate_mode == "update_empty":
                    status = "update"
                    action = "update_empty"
                    warnings.append("Lead duplicado: campos vazios serão atualizados.")
                else:
                    status = "update"
                    action = "overwrite"
                    warnings.append("Lead duplicado: todos os campos serão sobrescritos.")
            else:
                status = "create"
                action = "create"

        summary[status] += 1
        validated_rows.append(
            {
                "row_number": row_number,
                "status": status,
                "action": action,
                "errors": errors,
                "warnings": warnings,
                "values": values,
                "provided": provided,
                "duplicate_id": duplicate_id,
                "raw": row.get("_raw", row),
            }
        )

    return {"rows": validated_rows, "summary": summary}


def build_error_report_csv(
    validated_rows: list[dict], original_headers: list[str] | None = None
) -> str:
    """Build a CSV report with failed rows and their reasons."""
    error_rows = [row for row in validated_rows if row["status"] == "error"]
    if original_headers:
        headers = ["Linha"] + original_headers + ["Motivo"]
    else:
        headers = ["Linha", "Nome", "Empresa", "E-mail", "Etapa", "Motivo"]
    output = io.StringIO()
    writer = csv.writer(output, delimiter=";", lineterminator="\r\n")
    writer.writerow(headers)
    for row in error_rows:
        reason = " | ".join(row["errors"])
        if original_headers:
            raw = row.get("raw") or {}
            writer.writerow(
                [row.get("row_number")]
                + [raw.get(header, "") for header in original_headers]
                + [reason]
            )
        else:
            values = row.get("values") or {}
            writer.writerow(
                [
                    row.get("row_number"),
                    values.get("name", ""),
                    values.get("company", ""),
                    values.get("email", ""),
                    values.get("stage", ""),
                    reason,
                ]
            )
    return "\ufeff" + output.getvalue()


def compute_updated_record(existing_record: dict, row: dict) -> dict:
    """Compute the merged lead record for a duplicate row."""
    action = row["action"]
    values = row["values"]
    provided = row.get("provided", {})
    result = dict(existing_record)
    updatable_fields = [
        "name",
        "title",
        "company",
        "sector",
        "city",
        "linkedin",
        "site",
        "aniversario",
        "next_message",
        "next_touch_date",
        "decision_role",
        "conexao_sem_mensagem",
        "email",
        "phone",
        "source",
        "stage",
        "score",
        "value",
        "next_action_date",
        "owner",
        "tags",
        "notes",
    ]
    if action == "overwrite":
        for field in updatable_fields:
            result[field] = values[field]
        if values.get("created_at"):
            result["created_at"] = values["created_at"]
    elif action == "update_empty":
        for field in updatable_fields:
            if provided.get(field) and is_empty_value(existing_record.get(field)):
                result[field] = values[field]
    interactions = list(existing_record.get("interactions") or [])
    seen = {(item["date"], item["type"], item["text"].strip()) for item in interactions}
    for item in values.get("interactions") or []:
        key = (item["date"], item["type"], item["text"].strip())
        if key not in seen:
            interactions.append(item)
            seen.add(key)
    result["interactions"] = interactions
    return result


async def apply_import_rows(
    db, validated_rows: list[dict], existing_by_id: dict, now: datetime
) -> dict:
    """Persist validated import rows in the current transaction (flush only)."""
    from apps.api.models import InteractionORM, LeadORM
    from packages.core.models.lead import LeadSource, LeadStage

    summary = {"created": 0, "updated": 0, "ignored": 0, "errors": 0}
    for row in validated_rows:
        status = row["status"]
        if status == "error":
            summary["errors"] += 1
            continue
        if status == "ignore":
            summary["ignored"] += 1
            continue

        values = row["values"]
        if status == "update":
            lead = existing_by_id[row["duplicate_id"]]
            old_company_name = str((lead.contact_info or {}).get("company") or "")
            existing_record = lead_record_from_orm(lead)
            merged = compute_updated_record(existing_record, row)
            lead.name = merged["name"]
            lead.source = LeadSource(merged["source"])
            lead.stage = LeadStage(merged["stage"])
            lead.score = merged["score"]
            lead.priority = priority_for_score(merged["score"])
            lead.estimated_value = merged["value"]
            lead.next_action_date = merged["next_action_date"]
            lead.owner = merged["owner"]
            lead.decision_role = merged.get("decision_role") or DecisionRole.OTHER.value
            lead.next_message = merged.get("next_message") or None
            lead.tags = list(merged["tags"] or [])
            lead.notes = merged["notes"]
            contact = dict(lead.contact_info or {})
            contact.update(
                {
                    "title": merged["title"],
                    "company": merged["company"],
                    "sector": merged["sector"],
                    "city": merged["city"],
                    "linkedin": merged.get("linkedin") or None,
                    "site": merged.get("site") or None,
                    "aniversario": merged.get("aniversario") or None,
                    "conexao_sem_mensagem": merged.get("conexao_sem_mensagem") or None,
                    "email": merged["email"],
                    "phone": merged["phone"],
                }
            )
            lead.contact_info = contact
            from apps.api.services.companies import normalize_company_name
            from apps.api.services.company_service import (
                link_contact_to_company,
                update_company_fields,
            )
            from apps.api.models import CompanyORM

            defaults = {
                "stage": LeadStage(merged["stage"]),
                "owner": merged["owner"],
                "estimated_value": merged["value"],
                "next_action_date": merged["next_action_date"],
                "site": merged.get("site") or None,
                "next_message": merged.get("next_message") or None,
                "next_touch_date": merged.get("next_touch_date") or None,
            }
            if (
                normalize_company_name(old_company_name)
                != normalize_company_name(merged["company"])
                or lead.company_id is None
            ):
                await link_contact_to_company(
                    db,
                    lead,
                    merged["company"],
                    defaults=defaults,
                    validate_owner=False,
                )
            elif lead.company_id is not None:
                company = await db.get(CompanyORM, lead.company_id)
                if company is not None:
                    await update_company_fields(db, company, defaults, validate_owner=False)
            if merged.get("created_at"):
                created_value = merged["created_at"]
                if isinstance(created_value, str):
                    try:
                        lead.created_at = datetime.fromisoformat(created_value)
                    except ValueError:
                        pass
                elif isinstance(created_value, datetime):
                    lead.created_at = created_value
            lead.updated_at = now
            existing_keys = {
                (item.date, item.type, item.text.strip()) for item in (lead.interactions or [])
            }
            for interaction in values.get("interactions") or []:
                key = (interaction["date"], interaction["type"], interaction["text"].strip())
                if key not in existing_keys:
                    lead.interactions.append(
                        InteractionORM(
                            company_id=lead.company_id,
                            type=interaction["type"],
                            text=interaction["text"],
                            date=interaction["date"],
                            created_at=now,
                        )
                    )
                    existing_keys.add(key)
            summary["updated"] += 1
        elif status == "create":
            created_at = now
            if values.get("created_at"):
                try:
                    created_at = datetime.fromisoformat(values["created_at"])
                except ValueError:
                    created_at = now
            lead = LeadORM(
                name=values["name"],
                source=LeadSource(values["source"]),
                stage=LeadStage(values["stage"]),
                score=values["score"],
                priority=priority_for_score(values["score"]),
                decision_role=values.get("decision_role") or DecisionRole.OTHER.value,
                contact_info={
                    "title": values["title"],
                    "company": values["company"],
                    "sector": values["sector"],
                    "city": values["city"],
                    "linkedin": values.get("linkedin") or None,
                    "site": values.get("site") or None,
                    "aniversario": values.get("aniversario") or None,
                    "conexao_sem_mensagem": values.get("conexao_sem_mensagem") or None,
                    "email": values["email"],
                    "phone": values["phone"],
                },
                tags=list(values["tags"] or []),
                estimated_value=values["value"],
                notes=values["notes"],
                owner=values["owner"],
                next_message=values.get("next_message") or None,
                next_action_date=values["next_action_date"],
                created_at=created_at,
                updated_at=now,
            )
            from apps.api.services.company_service import link_contact_to_company

            await link_contact_to_company(
                db,
                lead,
                values["company"],
                defaults={
                    "stage": LeadStage(values["stage"]),
                    "owner": values["owner"],
                    "estimated_value": values["value"],
                    "next_action_date": values["next_action_date"],
                    "sector": values["sector"],
                    "city": values["city"],
                    "site": values.get("site") or None,
                    "next_message": values.get("next_message") or None,
                    "next_touch_date": values.get("next_touch_date") or None,
                },
                validate_owner=False,
            )
            for interaction in values.get("interactions") or []:
                lead.interactions.append(
                    InteractionORM(
                        company_id=lead.company_id,
                        type=interaction["type"],
                        text=interaction["text"],
                        date=interaction["date"],
                        created_at=now,
                    )
                )
            db.add(lead)
            summary["created"] += 1

    await db.flush()
    return summary
