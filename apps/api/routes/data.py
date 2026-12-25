"""Lead export/import API endpoints (admin only)."""

import csv
import io
import json
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from apps.api.database import get_db
from apps.api.models import CompanyORM, DataTransferLogORM, LeadORM, UserORM
from apps.api.rate_limit import (
    DATA_TRANSFER_BUCKET,
    DATA_TRANSFER_RATE_LIMIT,
    DATA_TRANSFER_WINDOW_SECONDS,
    rate_limit,
)
from apps.api.routes.admin import require_admin
from apps.api.services.lead_transfer import (
    ALLOWED_STAGE_LABELS,
    CSV_FIELDS,
    DUPLICATE_MODES,
    EXPORT_FIELD_LABELS,
    EXPORT_FIELDS,
    IMPORT_FIELD_KEYS,
    INTERACTION_LABELS,
    MAX_IMPORT_BYTES,
    MAX_IMPORT_ROWS,
    SOURCE_LABELS,
    apply_import_rows,
    apply_mapping,
    build_error_report_csv,
    lead_record_from_orm,
    parse_csv_bytes,
    parse_json_bytes,
    suggest_mapping,
    validate_rows,
)
from apps.api.services.team import get_team_responsibles

router = APIRouter()

STAGE_LABELS = dict(ALLOWED_STAGE_LABELS)


class ExportFilters(BaseModel):
    search: str | None = None
    owner: str | None = None


class ExportPreviewRequest(BaseModel):
    filters: ExportFilters | None = None
    scope: str | None = "all"


class ExportRequest(BaseModel):
    format: str = "csv"
    filters: ExportFilters | None = None
    scope: str | None = "all"
    fields: list[str] | None = None


def format_number(value: float | None) -> str:
    """Format a numeric value without currency and with a decimal point."""
    return f"{float(value or 0):.2f}"


def format_created_date(value) -> str:
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, str) and value:
        return value[:10]
    return ""


def filter_records(records: list[dict], filters: ExportFilters | None) -> list[dict]:
    if not filters:
        return records
    search = (filters.search or "").strip().lower()
    owner = (filters.owner or "").strip()
    result = []
    for record in records:
        if owner and owner.lower() not in ("all", "todas", "todos"):
            if (record.get("owner") or "") != owner:
                continue
        if search:
            haystack = [
                record.get("name") or "",
                record.get("company") or "",
                record.get("email") or "",
            ]
            if not any(search in value.lower() for value in haystack):
                continue
        result.append(record)
    return result


async def load_existing_leads(db: AsyncSession) -> tuple[list[LeadORM], list[dict]]:
    result = await db.execute(
        select(LeadORM).options(selectinload(LeadORM.company)).order_by(LeadORM.created_at.desc())
    )
    leads = list(result.scalars().all())
    return leads, [lead_record_from_orm(lead) for lead in leads]


async def unique_export_value(db: AsyncSession, records: list[dict]) -> float:
    """Sum company values once per active company plus unlinked lead values."""
    if not records:
        return 0.0
    ids = []
    for record in records:
        raw_id = record.get("id")
        if not raw_id:
            continue
        try:
            ids.append(raw_id if isinstance(raw_id, UUID) else UUID(str(raw_id)))
        except ValueError:
            continue
    if not ids:
        return 0.0
    leads = (await db.execute(select(LeadORM).where(LeadORM.id.in_(ids)))).scalars().all()
    company_ids = {lead.company_id for lead in leads if lead.company_id is not None}
    companies: dict = {}
    if company_ids:
        company_rows = (
            (await db.execute(select(CompanyORM).where(CompanyORM.id.in_(company_ids))))
            .scalars()
            .all()
        )
        companies = {company.id: company for company in company_rows}
    seen: set = set()
    total = 0.0
    for lead in leads:
        if lead.company_id is not None:
            company = companies.get(lead.company_id)
            if company is None or company.archived_at is not None:
                continue
            if lead.company_id not in seen:
                seen.add(lead.company_id)
                total += float(company.estimated_value or 0)
        else:
            total += float(lead.estimated_value or 0)
    return total


async def save_log(
    db: AsyncSession,
    kind: str,
    username: str,
    file_format: str,
    filename: str | None,
    row_count: int,
    result: str,
) -> None:
    db.add(
        DataTransferLogORM(
            kind=kind,
            username=username,
            format=file_format,
            filename=filename,
            row_count=row_count,
            result=result,
        )
    )
    await db.commit()


@router.get("/template")
async def download_template(
    db: AsyncSession = Depends(get_db),
    admin: UserORM = Depends(require_admin),
):
    """Download the CSV import template with a marked example row."""
    responsibles = await get_team_responsibles(db)
    owner = responsibles[0] if responsibles else ""
    headers = [EXPORT_FIELD_LABELS[field] for field in CSV_FIELDS]
    example = {
        "id": "exemplo",
        "name": "EXEMPLO - apague esta linha antes de importar",
        "title": "Diretora Comercial",
        "company": "Empresa Exemplo",
        "sector": "Varejo",
        "city": "São Paulo",
        "email": "exemplo@empresa.com",
        "phone": "(11) 90000-0000",
        "source": "Indicação",
        "stage": "Novo",
        "score": "50",
        "value": "12500.00",
        "next_action_date": "2026-12-31",
        "owner": owner,
        "tags": "Enterprise, Indicação",
        "notes": "Linha apenas de exemplo: apague antes de importar.",
        "created_at": datetime.utcnow().strftime("%Y-%m-%d"),
    }
    output = io.StringIO()
    writer = csv.writer(output, delimiter=";", lineterminator="\r\n")
    writer.writerow(headers)
    writer.writerow([example.get(field, "") for field in CSV_FIELDS])
    content = ("\ufeff" + output.getvalue()).encode("utf-8")
    filename = "modelo-importacao-leads.csv"
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post(
    "/export/preview",
    dependencies=[
        Depends(
            rate_limit(
                DATA_TRANSFER_BUCKET,
                DATA_TRANSFER_RATE_LIMIT,
                DATA_TRANSFER_WINDOW_SECONDS,
            )
        )
    ],
)
async def export_preview(
    payload: ExportPreviewRequest,
    db: AsyncSession = Depends(get_db),
    _admin: UserORM = Depends(require_admin),
):
    """Return how many leads match the requested export scope/filters."""
    _, records = await load_existing_leads(db)
    filters = payload.filters if payload.scope == "filtered" else None
    filtered = filter_records(records, filters)
    return {
        "count": len(filtered),
        "total_value": await unique_export_value(db, filtered),
    }


def serialize_export_value(field: str, record: dict):
    if field == "id":
        return record.get("id", "")
    if field == "source":
        return SOURCE_LABELS.get(record.get("source", ""), record.get("source", ""))
    if field == "stage":
        return STAGE_LABELS.get(record.get("stage", ""), record.get("stage", ""))
    if field == "tags":
        return list(record.get("tags") or [])
    if field == "next_action_date":
        return record.get("next_action_date") or ""
    if field == "created_at":
        return record.get("created_at")
    if field == "interactions":
        return [
            {
                "tipo": INTERACTION_LABELS.get(item["type"], item["type"]),
                "data": item["date"],
                "texto": item["text"],
            }
            for item in (record.get("interactions") or [])
        ]
    if field == "value":
        return float(record.get("value") or 0)
    if field == "score":
        return int(record.get("score") or 0)
    return record.get(field) or ""


@router.post(
    "/export",
    dependencies=[
        Depends(
            rate_limit(
                DATA_TRANSFER_BUCKET,
                DATA_TRANSFER_RATE_LIMIT,
                DATA_TRANSFER_WINDOW_SECONDS,
            )
        )
    ],
)
async def export_leads(
    payload: ExportRequest,
    db: AsyncSession = Depends(get_db),
    admin: UserORM = Depends(require_admin),
):
    """Export leads as CSV or JSON and log the operation."""
    file_format = (payload.format or "csv").lower()
    if file_format not in ("csv", "json"):
        raise HTTPException(status_code=400, detail="Formato inválido. Use CSV ou JSON.")

    _, records = await load_existing_leads(db)
    filters = payload.filters if payload.scope == "filtered" else None
    records = filter_records(records, filters)
    total_value = await unique_export_value(db, records)

    selected_fields = payload.fields or [field for field, _ in EXPORT_FIELDS]
    valid_fields = [field for field, _ in EXPORT_FIELDS]
    selected_fields = [field for field in valid_fields if field in selected_fields]
    if not selected_fields:
        raise HTTPException(status_code=400, detail="Selecione ao menos um campo para exportar.")

    now = datetime.utcnow()
    timestamp = now.strftime("%Y-%m-%d-%H%M")

    if file_format == "csv":
        csv_fields = [
            field for field in selected_fields if field != "interactions" and field in CSV_FIELDS
        ]
        output = io.StringIO()
        writer = csv.writer(output, delimiter=";", lineterminator="\r\n")
        writer.writerow([EXPORT_FIELD_LABELS[field] for field in csv_fields])
        for record in records:
            row = []
            for field in csv_fields:
                value = serialize_export_value(field, record)
                if field == "value":
                    row.append(format_number(record.get("value")))
                elif field == "tags":
                    row.append(",".join(value))
                elif field == "created_at":
                    row.append(format_created_date(value))
                elif field == "next_action_date":
                    row.append(str(value or ""))
                else:
                    row.append(str(value if value is not None else ""))
            writer.writerow(row)
        content = ("\ufeff" + output.getvalue()).encode("utf-8")
        media_type = "text/csv; charset=utf-8"
        extension = "csv"
    else:
        json_fields = [field for field in selected_fields]
        exported_leads = []
        for record in records:
            item = {}
            for field in json_fields:
                value = serialize_export_value(field, record)
                if field == "created_at":
                    if isinstance(value, datetime):
                        value = value.isoformat(timespec="seconds")
                    elif not value:
                        value = None
                item[EXPORT_FIELD_LABELS[field]] = value
            exported_leads.append(item)
        payload_json = {
            "versao": 1,
            "exportado_em": datetime.utcnow().isoformat(timespec="seconds") + "Z",
            "total_value": total_value,
            "leads": exported_leads,
        }
        content = json.dumps(payload_json, ensure_ascii=False, indent=2).encode("utf-8")
        media_type = "application/json; charset=utf-8"
        extension = "json"

    filename = f"voxxone-leads-{timestamp}.{extension}"
    if file_format == "csv":
        await save_log(
            db,
            kind="export",
            username=admin.username,
            file_format="csv",
            filename=filename,
            row_count=len(records),
            result="ok",
        )
    else:
        await save_log(
            db,
            kind="export",
            username=admin.username,
            file_format="json",
            filename=filename,
            row_count=len(records),
            result="ok",
        )
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def parse_upload_filename(filename: str | None) -> tuple[str, str]:
    original = filename or "arquivo"
    if "." not in original:
        return original, ""
    ext = original.rsplit(".", 1)[-1].lower()
    return original, ext


def parse_mapping_form(mapping: str | None, headers: list[str]) -> dict[str, str | None]:
    try:
        raw_mapping = json.loads(mapping) if mapping else {}
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status_code=400,
            detail="Mapeamento de colunas inválido. Revise o mapeamento e tente novamente.",
        ) from exc
    if not isinstance(raw_mapping, dict):
        raw_mapping = {}
    final = {}
    for field in IMPORT_FIELD_KEYS:
        header = raw_mapping.get(field)
        final[field] = header if header in headers else None
    return final


async def prepare_validation(
    db: AsyncSession,
    filename: str | None,
    data: bytes,
    mapping_raw: str | None,
    duplicate_mode: str,
) -> dict:
    original_filename, ext = parse_upload_filename(filename)
    if ext not in ("csv", "json"):
        raise HTTPException(
            status_code=400,
            detail="Formato de arquivo não suportado. Envie um arquivo .csv ou .json.",
        )
    if len(data) > MAX_IMPORT_BYTES:
        raise HTTPException(
            status_code=413,
            detail="O arquivo excede o limite de 10 MB. Divida o arquivo em partes menores e tente novamente.",
        )
    if duplicate_mode not in DUPLICATE_MODES:
        raise HTTPException(status_code=400, detail="Estratégia de duplicados inválida.")

    headers = None
    mapping = None
    unrecognized_columns: list[str] = []
    ignored_columns: list[str] = []
    if ext == "csv":
        try:
            parsed = parse_csv_bytes(data)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        headers = parsed["headers"]
        rows = parsed["rows"]
        if not headers:
            raise HTTPException(
                status_code=400, detail="O arquivo CSV está vazio ou sem cabeçalho."
            )
        suggested, auto_unrecognized = suggest_mapping(headers)
        if mapping_raw:
            mapping = parse_mapping_form(mapping_raw, headers)
        else:
            mapping = suggested
        used_headers = {header for header in mapping.values() if header}
        ignored_columns = [header for header in headers if header not in used_headers]
        unrecognized_columns = [header for header in auto_unrecognized if header in ignored_columns]
        mapped_rows = apply_mapping(rows, mapping)
    else:
        try:
            rows, _metadata = parse_json_bytes(data)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        mapped_rows = rows

    if len(mapped_rows) > MAX_IMPORT_ROWS:
        raise HTTPException(
            status_code=400,
            detail=f"O arquivo contém {len(mapped_rows)} linhas e excede o limite de {MAX_IMPORT_ROWS} por importação. Divida o arquivo e tente novamente.",
        )

    existing_leads, existing_records = await load_existing_leads(db)
    responsibles = await get_team_responsibles(db)
    validation = validate_rows(
        mapped_rows,
        existing_leads=existing_records,
        responsibles=responsibles,
        duplicate_mode=duplicate_mode,
    )
    return {
        "original_filename": original_filename,
        "ext": ext,
        "headers": headers,
        "mapping": mapping,
        "unrecognized_columns": unrecognized_columns,
        "ignored_columns": ignored_columns,
        "validation": validation,
        "existing_leads": existing_leads,
    }


def preview_row_display(row: dict) -> dict:
    values = row.get("values") or {}
    return {
        "row_number": row.get("row_number"),
        "name": values.get("name", ""),
        "email": values.get("email", ""),
        "company": values.get("company", ""),
        "stage": STAGE_LABELS.get(values.get("stage", ""), values.get("stage", "")),
        "source": SOURCE_LABELS.get(values.get("source", ""), values.get("source", "")),
        "score": values.get("score", ""),
        "value": values.get("value", 0),
        "next_action_date": values.get("next_action_date") or "",
        "owner": values.get("owner", ""),
        "status": row.get("status"),
        "errors": row.get("errors", []),
        "warnings": row.get("warnings", []),
    }


@router.post(
    "/import/preview",
    dependencies=[
        Depends(
            rate_limit(
                DATA_TRANSFER_BUCKET,
                DATA_TRANSFER_RATE_LIMIT,
                DATA_TRANSFER_WINDOW_SECONDS,
            )
        )
    ],
)
async def import_preview(
    file: UploadFile = File(...),
    mapping: str | None = Form(None),
    duplicate_mode: str = Form("ignore"),
    db: AsyncSession = Depends(get_db),
    _admin: UserORM = Depends(require_admin),
):
    """Parse, map and validate an import file for the preview step."""
    data = await file.read(MAX_IMPORT_BYTES + 1)
    prepared = await prepare_validation(db, file.filename, data, mapping, duplicate_mode)
    validation = prepared["validation"]
    preview_rows = [preview_row_display(row) for row in validation["rows"][:20]]
    return {
        "filename": prepared["original_filename"],
        "file_type": prepared["ext"],
        "headers": prepared["headers"],
        "mapping": prepared["mapping"],
        "unrecognized_columns": prepared["unrecognized_columns"],
        "ignored_columns": prepared["ignored_columns"],
        "preview": preview_rows,
        "summary": validation["summary"],
        "duplicate_mode": duplicate_mode,
    }


@router.post(
    "/import/commit",
    dependencies=[
        Depends(
            rate_limit(
                DATA_TRANSFER_BUCKET,
                DATA_TRANSFER_RATE_LIMIT,
                DATA_TRANSFER_WINDOW_SECONDS,
            )
        )
    ],
)
async def import_commit(
    file: UploadFile = File(...),
    mapping: str | None = Form(None),
    duplicate_mode: str = Form("ignore"),
    db: AsyncSession = Depends(get_db),
    admin: UserORM = Depends(require_admin),
):
    """Validate and persist an import atomically after final confirmation."""
    data = await file.read(MAX_IMPORT_BYTES + 1)
    prepared = await prepare_validation(db, file.filename, data, mapping, duplicate_mode)
    validation = prepared["validation"]
    rows = validation["rows"]
    existing_leads = prepared["existing_leads"]
    existing_by_id = {str(lead.id): lead for lead in existing_leads}
    now = datetime.utcnow()

    try:
        summary = await apply_import_rows(db, rows, existing_by_id, now)
        await db.commit()
    except Exception:
        await db.rollback()
        try:
            await save_log(
                db,
                kind="import",
                username=admin.username,
                file_format=prepared["ext"],
                filename=prepared["original_filename"],
                row_count=len(rows),
                result="erro: falha ao gravar a importação; nenhum dado foi gravado",
            )
        except Exception:
            await db.rollback()
        raise HTTPException(
            status_code=500,
            detail="Falha ao gravar a importação. Nenhum dado foi gravado. Verifique o arquivo e tente novamente.",
        ) from None

    try:
        await save_log(
            db,
            kind="import",
            username=admin.username,
            file_format=prepared["ext"],
            filename=prepared["original_filename"],
            row_count=len(rows),
            result=json.dumps(summary, ensure_ascii=False),
        )
    except Exception:
        await db.rollback()

    error_report = None
    report_filename = None
    if summary.get("errors", 0) > 0:
        error_report = build_error_report_csv(rows, prepared["headers"])
        report_filename = f"voxxone-leads-erros-{now.strftime('%Y-%m-%d-%H%M')}.csv"

    return {
        "summary": summary,
        "error_report": error_report,
        "error_report_filename": report_filename,
    }
