import os
import math
import logging
import struct

import json
import jwt

import datetime
from datetime import datetime, timezone

import dateutil
from dateutil.relativedelta import relativedelta

import pyodbc
import requests
from requests import Response

import azure.functions as func
from azure.identity import DefaultAzureCredential
from azure.keyvault.secrets import SecretClient
from azure.communication.email import EmailClient

app = func.FunctionApp(http_auth_level=func.AuthLevel.FUNCTION)

# ODBC Driver 18 + Managed Identity access-token option
SQL_COPT_SS_ACCESS_TOKEN = 1256
AZURE_SQL_SCOPE = "https://database.windows.net/.default"

LANDING_CONTEXT_KEYS = (
    "SourceSystemID",
    "TableObjectsSK",
    "PipelineRunLogSK",
    "SQL_SERVER",
    "SQL_DATABASE",
)

# --------------------------------------------------
# Helper methods
# --------------------------------------------------
# Get Environment - Gets associated functionapp variable
# Used to centralize EDW naming for ease of service
def get_environment(name: str) -> str:
    result = os.environ.get(name)

    if not result:
        raise RuntimeError(f"Required environment '{name}' is not configured.")
        
    return result

# Get Current Timezone - Gets current UTC time
def get_current_timezone() -> datetime:
    return datetime.now(timezone.utc)

# Parse Time String - Turns UTC time string to a UTC datetime
def parse_time_string(value: str) -> datetime:
    result = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))

    if result.tzinfo is None:
        result = result.replace(tzinfo=timezone.utc)
    
    return result.astimezone(timezone.utc)

# Parse Time Date - Turns UTC datetime to a UTC time string
def parse_time_date(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")

# Raise Error - Raises a runtime error
def raise_error(response: Response, operation_name: str) -> None:
    if response.ok:
        return

    try:
        response_detail: any = response.json()
    except ValueError:
        response_detail = response.text[:2000]

    logging.error("%s failed. HTTP status: %s. Response: %s",
        operation_name,
        response.status_code,
        response_detail)

    raise RuntimeError(f"{operation_name} failed with HTTP status {response.status_code}: {response_detail}")

# --------------------------------------------------
# Azure methods
# --------------------------------------------------
# Get Secret Client - Gets the SecretClient to get Azure KeyVault secrets
# Requires functionapp (or user if local testing) to have KeyVaultSecretUser IAM role to access
def get_secret_client() -> SecretClient:
    url_keyvault = get_environment("KEYVAULT_URL")
    credential = DefaultAzureCredential()

    return SecretClient(
        vault_url=url_keyvault,
        credential=credential
    )

# --------------------------------------------------
# SQL landing helpers (Managed Identity + ODBC Driver 18)
# ADF must pass SourceSystemID, TableObjectsSK, PipelineRunLogSK,
# SQL_SERVER, SQL_DATABASE on pull-page / data-manifest / overwrite-manifest.
# --------------------------------------------------
def require_landing_context(request_body: dict) -> dict:
    missing = [
        key for key in LANDING_CONTEXT_KEYS
        if request_body.get(key) is None or request_body.get(key) == ""
    ]
    if missing:
        raise ValueError(f"Missing required properties: {', '.join(missing)}")

    return {key: request_body[key] for key in LANDING_CONTEXT_KEYS}


def get_sql_access_token() -> bytes:
    credential = DefaultAzureCredential()
    token = credential.get_token(AZURE_SQL_SCOPE)
    token_bytes = token.token.encode("UTF-16-LE")
    return struct.pack(f"<I{len(token_bytes)}s", len(token_bytes), token_bytes)


def get_sql_connection(server: str, database: str) -> pyodbc.Connection:
    # tcp: prefix optional; ADF may pass hostname or fully qualified server
    server_name = server.strip()
    if not server_name.lower().startswith("tcp:"):
        server_name = f"tcp:{server_name}"

    if "," not in server_name:
        server_name = f"{server_name},1433"

    conn_str = (
        "Driver={ODBC Driver 18 for SQL Server};"
        f"Server={server_name};"
        f"Database={database};"
        "Encrypt=yes;"
        "TrustServerCertificate=no;"
    )

    return pyodbc.connect(
        conn_str,
        attrs_before={SQL_COPT_SS_ACCESS_TOKEN: get_sql_access_token()},
    )


def to_json_text(payload: any) -> str:
    return json.dumps(payload, ensure_ascii=False, default=str)


def as_utc_datetime(value: any):
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
    if isinstance(value, str):
        return parse_time_string(value)
    raise ValueError(f"Unsupported datetime value: {value!r}")


def insert_source_data_json(
    *,
    ctx: dict,
    entity: str,
    run_id: str,
    page_number: int,
    record_count: int,
    offset_value: int,
    part_doc: dict,
) -> int:
    sql = """
        INSERT INTO landing.SourceDataJSON (
            SourceSystemID,
            TableObjectsSK,
            Entity,
            RunId,
            PageNumber,
            RecordCount,
            OffsetValue,
            JSONDataObject,
            PipelineRunLogSK,
            PipelineCreatedDate
        )
        OUTPUT INSERTED.SourceDataJSONSK
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, SYSUTCDATETIME());
    """

    with get_sql_connection(ctx["SQL_SERVER"], ctx["SQL_DATABASE"]) as conn:
        cursor = conn.cursor()
        cursor.execute(
            sql,
            int(ctx["SourceSystemID"]),
            int(ctx["TableObjectsSK"]),
            entity,
            run_id,
            int(page_number),
            int(record_count),
            int(offset_value),
            to_json_text(part_doc),
            int(ctx["PipelineRunLogSK"]),
        )
        row = cursor.fetchone()
        conn.commit()
        return int(row[0])


def upsert_source_data_manifest(
    *,
    ctx: dict,
    entity: str,
    run_id: str,
    load_date: str,
    export_mode: str,
    started_at: datetime,
    completed_at: datetime,
    page_count: int,
    record_count: int,
    parts: list,
    status: str = "complete",
) -> int:
    parts_json = to_json_text(parts)
    started_utc = as_utc_datetime(started_at)
    completed_utc = as_utc_datetime(completed_at)
    updated_utc = get_current_timezone()

    sql = """
        MERGE landing.SourceDataManifest AS target
        USING (SELECT ? AS SourceSystemID, ? AS TableObjectsSK, ? AS RunId) AS source
            ON target.SourceSystemID = source.SourceSystemID
           AND target.TableObjectsSK = source.TableObjectsSK
           AND target.RunId = source.RunId
        WHEN MATCHED THEN UPDATE SET
            Entity = ?,
            LoadDate = ?,
            ExportMode = ?,
            StartedAtUtc = ?,
            CompletedAtUtc = ?,
            PageCount = ?,
            RecordCount = ?,
            PartsJson = ?,
            Status = ?,
            LastSuccessfulWatermarkUtc = ?,
            LastSuccessfulLoadDate = ?,
            LastSuccessfulRunId = ?,
            LastSuccessfulRecordCount = ?,
            UpdatedAtUtc = ?,
            PipelineRunLogSK = ?,
            PipelineCreatedDate = SYSUTCDATETIME()
        WHEN NOT MATCHED THEN INSERT (
            SourceSystemID,
            TableObjectsSK,
            Entity,
            RunId,
            LoadDate,
            ExportMode,
            StartedAtUtc,
            CompletedAtUtc,
            PageCount,
            RecordCount,
            PartsJson,
            Status,
            LastSuccessfulWatermarkUtc,
            LastSuccessfulLoadDate,
            LastSuccessfulRunId,
            LastSuccessfulRecordCount,
            UpdatedAtUtc,
            PipelineRunLogSK,
            PipelineCreatedDate,
            PipelineManifestLoaded
        )
        VALUES (
            ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, SYSUTCDATETIME(), 0
        )
        OUTPUT INSERTED.SourceDataManifestSK;
    """

    params = [
        # USING
        int(ctx["SourceSystemID"]),
        int(ctx["TableObjectsSK"]),
        run_id,
        # UPDATE
        entity,
        load_date,
        export_mode,
        started_utc.replace(tzinfo=None) if started_utc else None,
        completed_utc.replace(tzinfo=None) if completed_utc else None,
        int(page_count),
        int(record_count),
        parts_json,
        status,
        started_utc.replace(tzinfo=None) if started_utc else None,
        load_date,
        run_id,
        int(record_count),
        updated_utc.replace(tzinfo=None),
        int(ctx["PipelineRunLogSK"]),
        # INSERT
        int(ctx["SourceSystemID"]),
        int(ctx["TableObjectsSK"]),
        entity,
        run_id,
        load_date,
        export_mode,
        started_utc.replace(tzinfo=None) if started_utc else None,
        completed_utc.replace(tzinfo=None) if completed_utc else None,
        int(page_count),
        int(record_count),
        parts_json,
        status,
        started_utc.replace(tzinfo=None) if started_utc else None,
        load_date,
        run_id,
        int(record_count),
        updated_utc.replace(tzinfo=None),
        int(ctx["PipelineRunLogSK"]),
    ]

    with get_sql_connection(ctx["SQL_SERVER"], ctx["SQL_DATABASE"]) as conn:
        cursor = conn.cursor()
        cursor.execute(sql, params)
        row = cursor.fetchone()
        conn.commit()
        return int(row[0])


def overwrite_source_data_manifest(
    *,
    ctx: dict,
    entity: str,
    payload: dict,
) -> int:
    """
    Apply watermark-style fields from payload onto the latest Manifest row
    for Entity (optional RunId). Replaces former control watermark blob write.
    """
    run_id = payload.get("lastSuccessfulRunId") or payload.get("runId") or payload.get("RunId")
    watermark = as_utc_datetime(
        payload.get("lastSuccessfulWatermarkUtc") or payload.get("LastSuccessfulWatermarkUtc")
    )
    load_date = payload.get("lastSuccessfulLoadDate") or payload.get("LastSuccessfulLoadDate") or payload.get("load_date")
    record_count = payload.get("lastSuccessfulRecordCount")
    if record_count is None:
        record_count = payload.get("LastSuccessfulRecordCount")
    parts = payload.get("parts") or payload.get("PartsJson")
    updated = as_utc_datetime(payload.get("updatedAtUtc") or payload.get("UpdatedAtUtc")) or get_current_timezone()
    status = payload.get("status") or payload.get("Status") or "complete"

    parts_json = None
    if isinstance(parts, str):
        parts_json = parts
    elif parts is not None:
        parts_json = to_json_text(parts)

    sql = """
        ;WITH top_row AS (
            SELECT TOP (1) *
            FROM landing.SourceDataManifest
            WHERE SourceSystemID = ?
              AND TableObjectsSK = ?
              AND Entity = ?
              AND (? IS NULL OR RunId = ?)
            ORDER BY UpdatedAtUtc DESC, SourceDataManifestSK DESC
        )
        UPDATE top_row
        SET
            LastSuccessfulWatermarkUtc = COALESCE(?, LastSuccessfulWatermarkUtc),
            LastSuccessfulLoadDate = COALESCE(?, LastSuccessfulLoadDate),
            LastSuccessfulRunId = COALESCE(?, LastSuccessfulRunId),
            LastSuccessfulRecordCount = COALESCE(?, LastSuccessfulRecordCount),
            PartsJson = COALESCE(?, PartsJson),
            Status = COALESCE(?, Status),
            UpdatedAtUtc = ?,
            PipelineRunLogSK = ?
        OUTPUT INSERTED.SourceDataManifestSK;
    """

    with get_sql_connection(ctx["SQL_SERVER"], ctx["SQL_DATABASE"]) as conn:
        cursor = conn.cursor()
        cursor.execute(
            sql,
            int(ctx["SourceSystemID"]),
            int(ctx["TableObjectsSK"]),
            entity,
            run_id,
            run_id,
            watermark.replace(tzinfo=None) if watermark else None,
            load_date,
            run_id,
            int(record_count) if record_count is not None else None,
            parts_json,
            status,
            updated.replace(tzinfo=None),
            int(ctx["PipelineRunLogSK"]),
        )
        row = cursor.fetchone()
        if not row:
            raise RuntimeError(
                f"No landing.SourceDataManifest row found for entity={entity!r}, runId={run_id!r}."
            )
        conn.commit()
        return int(row[0])

# --------------------------------------------------
# Email methods
# --------------------------------------------------
# Get ACS Connection String - Gets email connestion string
def get_acs_connection_string() -> str:
    key_vault_url = get_environment("KEYVAULT_URL")
    secret_name = get_environment("ACS_EMAIL_SECRET_NAME")
    credential = DefaultAzureCredential()

    secret_client = SecretClient(
        vault_url=key_vault_url,
        credential=credential
    )

    secret = secret_client.get_secret(secret_name)

    return secret.value

# --------------------------------------------------
# NetSuite methods
# --------------------------------------------------
# Get NetSuite Config - Returns a dictionary of secret names and values from Azure KeyVault
def get_netsuite_config() -> dict[str, str]:
    secret_client = get_secret_client()

    secret_names = {
        "account_id"    : "NetSuite-AccountId",
        "cert_id"       : "NetSuite-CertificateId",
        "client_id"     : "NetSuite-ClientId",
        "private_key"   : "NetSuite-OATH2-PrivateKey"
    }

    config: dict[str, str] = {}

    for config_name, secret_name in secret_names.items():
        secret = secret_client.get_secret(secret_name)

        if not secret.value:
            raise RuntimeError(f"Secret '{secret_name}' is empty.")
        
        config[config_name] = secret.value.strip()

    return config

# Get Account Normal - Backend processing to get account name in proper format
def get_account_normal(account_id: str) -> str:
    return account_id.strip().lower().replace("_", "-")

# Create Client Assert - Creates the OAUTH 2.0 assertion for connecting to NetSuite
def create_client_assert(client_id: str, cert_id: str, priv_key: str, token_url: str) -> str:
    time_current = int(get_current_timezone().timestamp())

    jwt_headers = {
        "typ": "JWT",
        "alg": "PS256",
        "kid": cert_id
    }

    jwt_payload = {
        "iss": client_id,
        "scope": "rest_webservices, restlets",
        "aud": token_url,
        "iat": time_current,
        "exp": time_current + 300
    }

    client_assert = jwt.encode(
        payload=jwt_payload,
        key=priv_key,
        algorithm="PS256",
        headers=jwt_headers
    )

    # DEBUG - Gets non-sensitive return to check connection
    # assert_header = jwt.get_unverified_header(client_assert)
    # assert_payload = jwt.decode(client_assert, options={"verify_signature": False})

    # logging.info(f"Assert Header: {assert_header}")
    # logging.info(f"Assert Payload: {assert_payload}")

    return client_assert

# Get NetSuite Token - Gets the actual authentication token for connecting to NetSuite
def get_netsuite_token(token_url: str, client_assert: str) -> str:
    request_data = {
        "grant_type": "client_credentials",
        "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
        "client_assertion": client_assert
    }

    response = requests.post(
        token_url,
        headers={
            "Content-Type": "application/x-www-form-urlencoded"
        },
        data=request_data,
        timeout=30
    )

    raise_error(response=response, operation_name="NetSuite token request")

    response_body = response.json()
    access_token = response_body.get("access_token")

    if not access_token:
        raise RuntimeError("NetSuite token response did not contain an access_token")

    return access_token

# Get NetSuite Access - Combines create_client_assert and get_netsuite_token to get the access token
def get_netsuite_access(config: dict[str, str], host: str) -> str:
    token = (f"https://{host}.suitetalk.api.netsuite.com/services/rest/auth/oauth2/v1/token")

    client_assert = create_client_assert(
        client_id=config["client_id"],
        cert_id=config["cert_id"],
        priv_key=config["private_key"],
        token_url=token
    )

    access_token = get_netsuite_token(
        token_url=token,
        client_assert=client_assert
    )

    return access_token

# --------------------------------------------------
# Python methods
# --------------------------------------------------
# Python Record Count - Run the actual count query (Both incremental and full)
def python_record_count(counter: str, limitLower: str, limitHigher: str) -> int:
    query = f"{counter}"

    if limitLower or limitHigher:
        query += " WHERE"

        if limitLower:
            query += f" {limitLower}"

            if limitHigher:
                query += " AND"

        if limitHigher:
            query += f" {limitHigher}"

    config = get_netsuite_config()
    host = get_account_normal(config["account_id"])
    access_token = get_netsuite_access(config, host)

    suiteql_result = execute_suiteql(
        host=host,
        token=access_token,
        query=query,
        limit=1,
        offset=0
    )

    return int(suiteql_result.get("items", [])[0]["expr1"]);

# --------------------------------------------------
# Execute methods
# --------------------------------------------------
# Execute SuiteQL - Posts the actual query to NetSuite
def execute_suiteql(host: str, token: str, query: str, limit: int, offset: int) -> dict[str, any]:
    suiteql_url = (f"https://{host}.suitetalk.api.netsuite.com/services/rest/query/v1/suiteql")

    logging.info(f"Query: {query}")

    response = requests.post(
        suiteql_url,
        params={
            "limit": limit,
            "offset": offset
        },
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Prefer": "transient"
        },
        json={
            "q": query
        },
        timeout=240
    )

    raise_error(response=response, operation_name="NetSuite SuiteQL request")

    # data = response.json()
    # logging.info(f"count: {data.get("count", 0)}")
    # logging.info(f"hasMore: {data.get("hasMore", False)}")
    # logging.info(f"totalResults: {data.get("totalResults")}")

    return response.json()

# --------------------------------------------------
# Endpoint methods
# --------------------------------------------------
# NetSuite Query - Allows for a query to be posted to NetSuite
# Required JSON body: query, limit (between 1 and 1000, defaults 1000), offset (0 or greater, defaults 0)
@app.route(route="netsuite/query", methods=["POST"])

def netsuite_query(req: func.HttpRequest) -> func.HttpResponse:
    try:
        try:
            request_body = req.get_json()

        except ValueError:
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": "Request body must contain valid JSON"
                    }),
                status_code=400,
                mimetype="application/json"
            )

        query = request_body.get("query")
        if not isinstance(query, str) or not query.strip():
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": "The 'query' property is required."
                    }),
                status_code=400,
                mimetype="application/json"
            )

        limit = request_body.get("limit", 1000)
        if not isinstance(limit, int) or limit < 1 or limit > 1000:
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": "'limit' must be between 1 and 1000."
                    }),
                status_code=400,
                mimetype="application/json"
            )

        offset = request_body.get("offset", 0)
        if not isinstance(offset, int) or offset < 0:
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": "'offset' must be zero or greater."
                    }),
                status_code=400,
                mimetype="application/json"
            )

        config = get_netsuite_config()
        host = get_account_normal(config["account_id"])
        access_token = get_netsuite_access(config, host)

        suiteql_result = execute_suiteql(
            host=host,
            token=access_token,
            query=query.strip(),
            limit=limit,
            offset=offset
        )

        return func.HttpResponse(
            body=json.dumps({
                "success": True,
                "returnCode": 0,
                "returnMessage": "Success",
                "account": host,
                "limit": limit,
                "offset": offset,
                "count": suiteql_result.get("count", 0),
                "totalResults": suiteql_result.get("totalResults"),
                "hasMore": suiteql_result.get("hasMore", False),
                "items": suiteql_result.get("items", []),
                "links": suiteql_result.get("links", [])
                }),
            status_code=200,
            mimetype="application/json"
        )

    except Exception as exception:
        # logging.exception("NetSuite Function request failed.")

        return func.HttpResponse(
            body=json.dumps({
                "success": False,
                "returnCode": 500,
                "returnMessage": str(exception)
                }),
            status_code=500,
            mimetype="application/json"
        )

# NetSuite Record Count - Gets the count of a record from NetSuite
# Required JSON body: counter SQL
# Optional JSON body: limitLower, limitHigher
@app.route(route="netsuite/record-count", methods=["POST"])

def netsuite_record_count(req: func.HttpRequest) -> func.HttpResponse:
    try:
        try:
            request_body = req.get_json()

        except ValueError:
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": "Request body must contain valid JSON"
                    }),
                status_code=400,
                mimetype="application/json"
            )

        counter = request_body.get("counter")
        if not isinstance(counter, str) or not counter.strip():
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": "The 'counter' property is required."
                    }),
                status_code=400,
                mimetype="application/json"
            )

        limit_lower = request_body.get("limitLower")
        limit_higher = request_body.get("limitHigher")

        return func.HttpResponse(
            body=json.dumps({
                "success": True,
                "returnCode": 0,
                "returnMessage": "Success",
                "count": python_record_count(counter=counter, limitLower=limit_lower, limitHigher=limit_higher),
                }),
            status_code=200,
            mimetype="application/json"
        )

    except Exception as exception:
        # logging.exception("NetSuite Function request failed.")

        return func.HttpResponse(
            body=json.dumps({
                "success": False,
                "returnCode": 500, 
                "returnMessage": str(exception)}),
            status_code=500,
            mimetype="application/json"
        )

# NetSuite Record Split - Splits large data tables into incremental parts for split loading
# Required JSON body: entity, counter, limitLower, limitHigher
# Optional JSON body: pageStart (defaults 0), limitStart (defaults limitHigher to 2020-01-01)
@app.route(route="netsuite/record-split", methods=["POST"])

def netsuite_record_split(req: func.HttpRequest) -> func.HttpResponse:
    try:
        try:
            request_body = req.get_json()

        except ValueError:
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": "Request body must contain valid JSON"
                    }),
                status_code=400,
                mimetype="application/json"
            )

        entity = request_body.get("entity")
        if not isinstance(entity, str) or not entity.strip():
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": "The 'entity' property is required."
                    }),
                status_code=400,
                mimetype="application/json"
            )

        counter = request_body.get("counter")
        if not isinstance(counter, str) or not counter.strip():
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": "The 'counter' property is required."
                    }),
                status_code=400,
                mimetype="application/json"
            )

        limitLower = request_body.get("limitLower")
        if not isinstance(limitLower, str) or not limitLower:
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": "The 'limitLower' property is required."
                    }),
                status_code=400,
                mimetype="application/json"
            )

        limitHigher = request_body.get("limitHigher")
        if not isinstance(limitHigher, str) or not limitHigher:
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": "The 'limitHigher' property is required."
                    }),
                status_code=400,
                mimetype="application/json"
            )

        pageStart = request_body.get("pageStart")
        if not isinstance(pageStart, int) or not pageStart:
            pageStart = 0

        dateStart = request_body.get("limitStart")

        records = 0
        pageCount = 0
        result = []
        
        # Initial run
        if not isinstance(dateStart, str) or not dateStart:
            limitHigher = limitHigher.replace("{value}", "2020-01-01")

            records = int(python_record_count(counter=counter, limitLower="", limitHigher=limitHigher))
            pageCount = (math.trunc(records / 1000) + 1) if records > 0 else 0
            pageCount += pageStart

            result.append({
                "sectStart": "",
                "sectEnd": "2020-01-01",
                "records": records,
                "pageStart": pageStart,
                "pageOffset": pageCount
            })

        # Subsequent runs
        else:
            dateStart = datetime.strptime(dateStart, "%Y-%m-%d")
            dateNext = dateStart + relativedelta(months=12)

            limitLower = limitLower.replace("{value}", dateStart.strftime("%Y-%m-%d"))
            limitHigher = limitHigher.replace("{value}", dateNext.strftime("%Y-%m-%d"))

            records = int(python_record_count(counter=counter, limitLower=limitLower, limitHigher=limitHigher))
            pageCount = (math.trunc(records / 1000) + 1) if records > 0 else 0
            pageCount += pageStart

            result.append({
                "sectStart": dateStart.strftime("%Y-%m-%d"),
                "sectEnd": dateNext.strftime("%Y-%m-%d"),
                "records": records,
                "pageStart": pageStart,
                "pageOffset": pageCount
            })

        return func.HttpResponse(
            body=json.dumps({
                "success": True,
                "returnCode": 0,
                "returnMessage": "Success",
                "records": result,
                "count": records
                }),
            status_code=200,
            mimetype="application/json"
        )

    except Exception as exception:
        # logging.exception("NetSuite Function request failed.")

        return func.HttpResponse(
            body=json.dumps({
                "success": False,
                "returnCode": 500, 
                "returnMessage": str(exception)}),
            status_code=500,
            mimetype="application/json"
        )

# NetSuite Data Pull Page - Pulls up to 1000 rows from a NetSuite record
# Required JSON body: entity, loaded, run_id, page, offset,
#   SourceSystemID, TableObjectsSK, PipelineRunLogSK, SQL_SERVER, SQL_DATABASE
# Optional JSON body: selector, limitLower, limitHigher, limitOrder
@app.route(route="netsuite/data-pull-page", methods=["POST"])

def netsuite_data_pull_page(req: func.HttpRequest) -> func.HttpResponse:
    started = get_current_timezone()

    try:
        try:
            request_body = req.get_json()
        except ValueError:
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": "Request body must contain valid JSON"
                    }),
                status_code=400,
                mimetype="application/json"
            )

        try:
            landing_ctx = require_landing_context(request_body)
        except ValueError as validation_error:
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": str(validation_error)
                    }),
                status_code=400,
                mimetype="application/json"
            )

        entity = request_body.get("entity")
        if not isinstance(entity, str) or not entity.strip():
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": "The 'entity' property is required."
                    }),
                status_code=400,
                mimetype="application/json"
            )

        loaded = request_body.get("loaded")
        if not isinstance(loaded, str) or not loaded.strip():
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": "The 'loaded' property is required."
                    }),
                status_code=400,
                mimetype="application/json"
            )

        if loaded == "-1":
            loaded = datetime.today().isoformat()

        run_id = request_body.get("run_id")
        if not isinstance(run_id, str) or not run_id.strip():
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": "The 'run_id' property is required."
                    }),
                status_code=400,
                mimetype="application/json"
            )

        page = int(request_body.get("page"))
        if not isinstance(page, int):
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": "The 'page' property is required."
                    }),
                status_code=400,
                mimetype="application/json"
            )

        offset = int(request_body.get("offset"))
        if not isinstance(offset, int):
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": "The 'offset' property is required."
                    }),
                status_code=400,
                mimetype="application/json"
            )

        config = get_netsuite_config()
        host = get_account_normal(config["account_id"])
        access_token = get_netsuite_access(config, host)
        limit = 1000

        query = ""

        # Add initial select statement
        selector = request_body.get("selector")
        if not isinstance(selector, str) or not selector.strip():
            query = f"SELECT * FROM {entity}"
        else:
            query = f"{selector}"

        limitLower = request_body.get("limitLower")
        limitHigher = request_body.get("limitHigher")

        # Add limit (For split and incremental load)
        if limitLower:
            query += f" WHERE {limitLower}"

            # Higher and lower limits
            if limitHigher:
                query += f" AND "

        # Add higher limit
        if limitHigher:
            if not limitLower:
                query += " WHERE "

            query += f"{limitHigher}"

        # Add order by statement
        limitOrder = request_body.get("limitOrder")
        if limitOrder:
            query += f" ORDER BY {limitOrder}"

        suiteql_result = execute_suiteql(
            host=host,
            token=access_token,
            query=query.strip(),
            limit=limit,
            offset=offset
        )

        items = suiteql_result.get("items") or []
        part_doc = {
            "source": "netsuite",
            "entity": entity,
            "runId": run_id,
            "extractedAtUtc": parse_time_date(get_current_timezone()),
            "pageNumber": page,
            "offset": offset,
            "recordCount": len(items),
            "records": items,
        }

        source_data_json_sk = insert_source_data_json(
            ctx=landing_ctx,
            entity=entity,
            run_id=run_id,
            page_number=page,
            record_count=len(items),
            offset_value=offset,
            part_doc=part_doc,
        )

        return func.HttpResponse(
            json.dumps({
                "success": True,
                "returnCode": 0,
                "returnMessage": "Success",
                "loaded": loaded,
                "runId": run_id,
                "entity": entity,
                "page": page,
                "offset": offset,
                "sourceDataJSONSK": source_data_json_sk,
                "records": len(items),
                "startedAtUtc": parse_time_date(started),
                "completedAtUtc": parse_time_date(get_current_timezone())
            }),
            status_code=200,
            mimetype="application/json"
        )

    except Exception as exception:
        return func.HttpResponse(
            body=json.dumps({
                "success": False,
                "returnCode": 500,
                "returnMessage": str(exception)
                }),
            status_code=500,
            mimetype="application/json"
        )

# NetSuite Data Manifest
# Required JSON body: entity, loaded, run_id, parts, records, load_type, started,
#   SourceSystemID, TableObjectsSK, PipelineRunLogSK, SQL_SERVER, SQL_DATABASE
# Optional JSON body: load_array
@app.route(route="netsuite/data-manifest", methods=["POST"])

def netsuite_data_manifest(req: func.HttpRequest) -> func.HttpResponse:
    try:
        try:
            request_body = req.get_json()
        except ValueError:
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": "Request body must contain valid JSON"
                    }),
                status_code=400,
                mimetype="application/json"
            )

        try:
            landing_ctx = require_landing_context(request_body)
        except ValueError as validation_error:
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": str(validation_error)
                    }),
                status_code=400,
                mimetype="application/json"
            )

        entity = request_body.get("entity")
        if not isinstance(entity, str) or not entity.strip():
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": "The 'entity' property is required."
                    }),
                status_code=400,
                mimetype="application/json"
            )

        started = request_body.get("started")
        if not isinstance(started, str) or not started.strip():
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": "The 'started' property is required."
                    }),
                status_code=400,
                mimetype="application/json"
            )
        started = parse_time_string(started)

        loaded = request_body.get("loaded")
        if not isinstance(loaded, str) or not loaded.strip():
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": "The 'loaded' property is required."
                    }),
                status_code=400,
                mimetype="application/json"
            )

        run_id = request_body.get("run_id")
        if not isinstance(run_id, str) or not run_id.strip():
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": "The 'run_id' property is required."
                    }),
                status_code=400,
                mimetype="application/json"
            )

        parts = request_body.get("parts")
        if not isinstance(parts, list):
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": "The 'parts' property is required."
                    }),
                status_code=400,
                mimetype="application/json"
            )

        records = request_body.get("records")
        if not isinstance(records, int):
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": "The 'records' property is required."
                    }),
                status_code=400,
                mimetype="application/json"
            )

        load_type = request_body.get("load_type")
        if not isinstance(load_type, str):
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": "The 'load_type' property is required."
                    }),
                status_code=400,
                mimetype="application/json"
            )

        load_array = list(request_body.get("load_array") or [])

        if load_type == "full":
            load_array.clear()

        completed = get_current_timezone()
        parts_for_manifest = load_array + list(parts)

        source_data_manifest_sk = upsert_source_data_manifest(
            ctx=landing_ctx,
            entity=entity,
            run_id=run_id,
            load_date=loaded,
            export_mode=load_type,
            started_at=started,
            completed_at=completed,
            page_count=len(parts),
            record_count=records,
            parts=parts_for_manifest,
            status="complete",
        )

        return func.HttpResponse(
            json.dumps({
                "success": True,
                "returnCode": 0,
                "returnMessage": "Success",
                "mode": "list",
                "entity": entity,
                "pageCount": len(parts),
                "recordCount": records,
                "sourceDataManifestSK": source_data_manifest_sk,
                "startedAtUtc": parse_time_date(started),
                "completedAtUtc": parse_time_date(completed)
            }),
            status_code=200,
            mimetype="application/json"
        )

    except Exception as exception:
        return func.HttpResponse(
            body=json.dumps({
                "success": False,
                "returnCode": 500,
                "returnMessage": str(exception)
                }),
            status_code=500,
            mimetype="application/json"
        )

# NetSuite Overwrite Manifest (SQL watermark fields; no control blob)
# Required JSON body: entity, payload|blob,
#   SourceSystemID, TableObjectsSK, PipelineRunLogSK, SQL_SERVER, SQL_DATABASE
@app.route(route="netsuite/overwrite-manifest", methods=["POST"])
def netsuite_overwrite_manifest(req: func.HttpRequest) -> func.HttpResponse:
    try:
        try:
            request_body = req.get_json()
        except ValueError:
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": "Request body must contain valid JSON"
                    }),
                status_code=400,
                mimetype="application/json"
            )

        try:
            landing_ctx = require_landing_context(request_body)
        except ValueError as validation_error:
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": str(validation_error)
                    }),
                status_code=400,
                mimetype="application/json"
            )

        entity = request_body.get("entity")
        if not isinstance(entity, str) or not entity.strip():
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": "The 'entity' property is required."
                    }),
                status_code=400,
                mimetype="application/json"
            )

        payload = request_body.get("payload")
        if payload is None:
            payload = request_body.get("blob")
        if not isinstance(payload, dict) or not payload:
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": "The 'payload' (or legacy 'blob') object is required."
                    }),
                status_code=400,
                mimetype="application/json"
            )

        source_data_manifest_sk = overwrite_source_data_manifest(
            ctx=landing_ctx,
            entity=entity,
            payload=payload,
        )

        return func.HttpResponse(
            json.dumps({
                "success": True,
                "returnCode": 0,
                "returnMessage": "Success",
                "sourceDataManifestSK": source_data_manifest_sk,
            }),
            status_code=200,
            mimetype="application/json"
        )

    except Exception as exception:
        return func.HttpResponse(
            body=json.dumps({
                "success": False,
                "returnCode": 500,
                "returnMessage": str(exception)
                }),
            status_code=500,
            mimetype="application/json"
        )

# NetSuite Saved Search
# Required JSON body: script_id, deploy_id, search_id, limit (between 1 and 1000, defaults 1000), offset (0 or greater, defaults 0)
@app.route(route="netsuite/saved-search", methods=["POST"])

def netsuite_saved_search(req: func.HttpRequest) -> func.HttpResponse:
    try:
        try:
            request_body = req.get_json()

        except ValueError:
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": "Request body must contain valid JSON"
                    }),
                status_code=400,
                mimetype="application/json"
            )

        script_id = request_body.get("script_id")
        if not isinstance(script_id, str) or not script_id.strip():
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": "The 'script_id' property is required."
                    }),
                status_code=400,
                mimetype="application/json"
            )

        deploy_id = request_body.get("deploy_id")
        if not isinstance(deploy_id, str) or not deploy_id.strip():
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": "The 'deploy_id' property is required."
                    }),
                status_code=400,
                mimetype="application/json"
            )

        search_id = request_body.get("search_id")
        if not isinstance(search_id, str) or not search_id.strip():
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": "The 'search_id' property is required."
                    }),
                status_code=400,
                mimetype="application/json"
            )

        limit = request_body.get("limit", 1000)
        if not isinstance(limit, int) or limit < 1 or limit > 1000:
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": "'limit' must be between 1 and 1000."
                    }),
                status_code=400,
                mimetype="application/json"
            )

        offset = request_body.get("offset", 0)
        if not isinstance(offset, int) or offset < 0:
            return func.HttpResponse(
                body=json.dumps({
                    "success": False,
                    "returnCode": 400,
                    "returnMessage": "'offset' must be zero or greater."
                    }),
                status_code=400,
                mimetype="application/json"
            )

        config = get_netsuite_config()
        host = get_account_normal(config["account_id"])
        access_token = get_netsuite_access(config, host)

        search_url = (f"https://{host}.restlets.api.netsuite.com/app/site/hosting/restlet.nl?script={script_id}&deploy={deploy_id}")

        # logging.info(search_url)
    
        response = requests.post(
            search_url,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json"
            },
            json={
                "search_Id": search_id,
                "offset": offset,
                "size": limit
            },
            timeout=180
        )

        # logging.info(response.status_code)
        # logging.info(response.text)
    
        raise_error(response=response, operation_name="NetSuite SuiteQL request")
    
        return response.json()

    except Exception as exception:
        # logging.exception("NetSuite Function request failed.")

        return func.HttpResponse(
            body=json.dumps({
                "success": False,
                "returnCode": 500,
                "returnMessage": str(exception)
                }),
            status_code=500,
            mimetype="application/json"
        )

# Azure Send Mail
# Required JSON body: to/cc/bcc, subject, plainText/html
@app.route(route="AzureSendMail", methods=["POST"])

def AzureSendMail(req: func.HttpRequest) -> func.HttpResponse:
    # logging.info("AzureSendMail request received.")

    try:
        request_body = req.get_json()
    except ValueError:
        return func.HttpResponse(
            json.dumps({
                "success": False,
                "returnCode": 400,
                "returnMessage": "Request body must be valid JSON."
            }),
            status_code=400,
            mimetype="application/json"
        )

    to_addresses = request_body.get("to")
    cc_addresses = request_body.get("cc")
    bcc_addresses = request_body.get("bcc")

    # Convert comma-delimited recipient strings into lists.
    to_list = [
        address.strip()
        for address in (to_addresses or "").split(",")
        if address.strip()
    ]

    cc_list = [
        address.strip()
        for address in (cc_addresses or "").split(",")
        if address.strip()
    ]

    bcc_list = [
        address.strip()
        for address in (bcc_addresses or "").split(",")
        if address.strip()
    ]

    # At least one recipient is required.
    if not to_list and not cc_list and not bcc_list:
        return func.HttpResponse(
            json.dumps({
                "success": False,
                "returnCode": 400,
                "returnMessage": "At least one 'to', 'cc', or 'bcc' address is required."
            }),
            status_code=400,
            mimetype="application/json"
        )

    subject = request_body.get("subject")
    if not subject:
        return func.HttpResponse(
            json.dumps({
                "success": False,
                "returnCode": 400,
                "returnMessage": "'subject' is required."
            }),
            status_code=400,
            mimetype="application/json"
        )

    plain_text = request_body.get("plainText")
    html_body = request_body.get("html")
    if not plain_text and not html_body:
        return func.HttpResponse(
            json.dumps({
                "success": False,
                "returnCode": 400,
                "returnMessage": "Either 'plainText' or 'html' is required."
            }),
            status_code=400,
            mimetype="application/json"
        )

    try:
        connection_string = get_acs_connection_string()

        email_client = EmailClient.from_connection_string(
            connection_string
        )

        content = {
            "subject": subject
        }

        if plain_text:
            content["plainText"] = plain_text

        if html_body:
            content["html"] = html_body

        recipients = {}

        if to_list:
            recipients["to"] = [
                {"address": address}
                for address in to_list
            ]

        if cc_list:
            recipients["cc"] = [
                {"address": address}
                for address in cc_list
            ]

        if bcc_list:
            recipients["bcc"] = [
                {"address": address}
                for address in bcc_list
            ]

        message = {
            "senderAddress": "DoNotReply@waltonsignage.com",
            "recipients": recipients,
            "content": content
        }

        poller = email_client.begin_send(message)
        result = poller.result()

        # logging.info(f"ACS email send completed. Operation ID: {result.get("id")}")

        return func.HttpResponse(
            json.dumps({
                "success": True,
                "returnCode": 0,
                "returnMessage": "Success",
                "operationId": result.get("id"),
                "status": result.get("status"),
                "recipientCount": len(to_list) + len(cc_list) + len(bcc_list)
            }),
            status_code=200,
            mimetype="application/json"
        )

    except Exception:
        # logging.exception("AzureSendMail failed.")

        return func.HttpResponse(
            json.dumps({
                "success": False,
                "returnCode": 500,
                "returnMessage": "Email send failed. Check Function logs for details."
            }),
            status_code=500,
            mimetype="application/json"
        )