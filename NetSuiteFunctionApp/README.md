# NetSuite Function App

Python Azure Functions (v2 programming model) that pull NetSuite SuiteQL pages and land them in SQL `landing` tables via **Managed Identity** + **ODBC Driver 18** (`pyodbc`). Blob bronze/control writes are removed.

## Runtime

- `FUNCTIONS_WORKER_RUNTIME=python`
- Entry: `function_app.py`
- Auth to Azure SQL: Entra access token for `https://database.windows.net/.default` (Function App MI / local developer identity)
- NetSuite secrets: Key Vault (`KEYVAULT_URL`)

## App settings / local.settings keys (names only)

| Key | Purpose |
|-----|---------|
| `FUNCTIONS_WORKER_RUNTIME` | `python` |
| `AzureWebJobsStorage` | Functions host storage |
| `KEYVAULT_URL` | NetSuite + ACS secrets |
| `ACS_EMAIL_SECRET_NAME` | ACS email connection-string secret name |

ADF passes SQL target and landing keys **in the request body** (not app settings): `SQL_SERVER`, `SQL_DATABASE`, `SourceSystemID`, `TableObjectsSK`, `PipelineRunLogSK`.

Removed from this path: `STORAGE_ACCOUNT_URL`, `BRONZE_CONTAINER`, `CONTROL_CONTAINER`.

## Landing tables

Apply `scripts/alter-landing-sourcedata-sql-landing.sql` on the Azure SQL database that hosts `landing`.

### `landing.SourceDataJSON`

| Column | Notes |
|--------|-------|
| `SourceDataJSONSK` | Identity PK |
| `SourceSystemID` | From ADF |
| `TableObjectsSK` | From ADF (`bigint`) |
| `Entity` | NS entity / table |
| `RunId` | Pipeline run id |
| `PageNumber` | Page index |
| `RecordCount` | Rows in page |
| `OffsetValue` | SuiteQL offset |
| `JSONDataObject` | Full `part_doc` JSON |
| `PipelineRunLogSK` | From ADF |
| `PipelineCreatedDate` | UTC insert time |

### `landing.SourceDataManifest` (slim)

| Column | Notes |
|--------|-------|
| `SourceDataManifestSK` | Identity PK |
| `SourceSystemID` | From ADF |
| `TableObjectsSK` | From ADF (`bigint`) |
| `JSONManifest` | Full manifest + watermark JSON (`varchar(max)`) |
| `PipelineRunLogSK` | From ADF |
| `PipelineCreatedDate` | UTC |
| `PipelineManifestLoaded` | Downstream flag (default 0) |

No Entity/RunId/watermark columns on the table — those live inside `JSONManifest`.

### Sample `JSONManifest` shape (`data-manifest`)

```json
{
  "source": "netsuite",
  "exportMode": "incremental",
  "entity": "transaction",
  "runId": "adf-run-guid",
  "loadDate": "2026-03-07",
  "startedAtUtc": "2026-03-07T12:00:00Z",
  "completedAtUtc": "2026-03-07T12:05:00Z",
  "status": "complete",
  "pageCount": 2,
  "recordCount": 1500,
  "parts": ["part-00001", "part-00002"],
  "lastSuccessfulWatermarkUtc": "2026-03-07T12:00:00Z",
  "lastSuccessfulLoadDate": "2026-03-07",
  "lastSuccessfulRunId": "adf-run-guid",
  "lastSuccessfulRecordCount": 1500,
  "updatedAtUtc": "2026-03-07T12:05:00Z"
}
```

### Manifest INSERT

```sql
INSERT INTO landing.SourceDataManifest (
    SourceSystemID,
    TableObjectsSK,
    JSONManifest,
    PipelineRunLogSK,
    PipelineCreatedDate,
    PipelineManifestLoaded
)
VALUES (?, ?, ?, ?, SYSUTCDATETIME(), 0);
```

## Sample ADF request bodies

### `POST /api/netsuite/data-pull-page`

```json
{
  "entity": "transaction",
  "loaded": "2026-03-07",
  "run_id": "adf-run-guid",
  "page": 1,
  "offset": 0,
  "selector": "SELECT id, lastmodifieddate FROM transaction",
  "limitLower": "lastmodifieddate >= '2026-01-01'",
  "limitHigher": "lastmodifieddate < '2026-02-01'",
  "limitOrder": "id",
  "SourceSystemID": 1,
  "TableObjectsSK": 42,
  "PipelineRunLogSK": 1001,
  "SQL_SERVER": "your-sql.database.windows.net",
  "SQL_DATABASE": "NetSuite"
}
```

Persists `part_doc` into `landing.SourceDataJSON.JSONDataObject`.

### `POST /api/netsuite/data-manifest`

```json
{
  "entity": "transaction",
  "loaded": "2026-03-07",
  "run_id": "adf-run-guid",
  "started": "2026-03-07T12:00:00Z",
  "parts": ["part-00001", "part-00002"],
  "records": 1500,
  "load_type": "incremental",
  "load_array": [],
  "SourceSystemID": 1,
  "TableObjectsSK": 42,
  "PipelineRunLogSK": 1001,
  "SQL_SERVER": "your-sql.database.windows.net",
  "SQL_DATABASE": "NetSuite"
}
```

INSERTs one slim Manifest row; tracking + watermark fields are inside `JSONManifest`.

### `POST /api/netsuite/overwrite-manifest`

```json
{
  "entity": "transaction",
  "payload": {
    "entity": "transaction",
    "lastSuccessfulWatermarkUtc": "2026-03-07T12:00:00Z",
    "lastSuccessfulLoadDate": "2026-03-07",
    "lastSuccessfulRunId": "adf-run-guid",
    "lastSuccessfulRecordCount": 1500,
    "updatedAtUtc": "2026-03-07T12:05:00Z",
    "parts": ["part-00001", "part-00002"],
    "status": "complete"
  },
  "SourceSystemID": 1,
  "TableObjectsSK": 42,
  "PipelineRunLogSK": 1001,
  "SQL_SERVER": "your-sql.database.windows.net",
  "SQL_DATABASE": "NetSuite"
}
```

Updates the latest Manifest row for that entity (and runId when present) by replacing `JSONManifest`; INSERTs if none found. Legacy key `blob` is accepted as an alias for `payload`.

## Verify

1. Deploy Function App; grant MI `Key Vault Secrets User` and Azure SQL Entra user / db role for `landing` write.
2. Run DDL script on the target database (slim Manifest).
3. Call `data-pull-page`; confirm `SourceDataJSON` row with `part_doc` in `JSONDataObject`.
4. Call `data-manifest`; confirm `SourceDataManifest` row with tracking/watermark keys inside `JSONManifest`.
5. Confirm no writes to bronze/control blob containers for these routes.

## Note on downstream OPENJSON

`scripts/load-childlines-from-sourcedatajson.sql` currently treats `JSONDataObject` as a root JSON **array**. With SQL landing, the payload is the full `part_doc` object — child extractors should use `OPENJSON(JSONDataObject, '$.records')` in a follow-up change.

## Deploy note

Repo source of truth: `C:\EZGoldLayer\NetSuiteFunctionApp`. Phillip may also deploy from `c:\VSCode\NetSuiteFunctionApp` — copy `function_app.py` there before publish.
