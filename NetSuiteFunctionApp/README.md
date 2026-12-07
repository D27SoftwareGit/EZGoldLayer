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
| `TableObjectsSK` | From ADF |
| `Entity` | NS entity / table |
| `RunId` | Pipeline run id |
| `PageNumber` | Page index |
| `RecordCount` | Rows in page |
| `OffsetValue` | SuiteQL offset |
| `JSONDataObject` | Full `part_doc` JSON |
| `PipelineRunLogSK` | From ADF |
| `PipelineCreatedDate` | UTC insert time |

### `landing.SourceDataManifest`

| Column | Notes |
|--------|-------|
| `SourceDataManifestSK` | Identity PK |
| `SourceSystemID` | From ADF |
| `TableObjectsSK` | From ADF |
| `Entity` | NS entity |
| `RunId` | Run id (unique with system + table) |
| `LoadDate` | ADF `loaded` |
| `ExportMode` | ADF `load_type` |
| `StartedAtUtc` / `CompletedAtUtc` | Run window |
| `PageCount` / `RecordCount` | Totals |
| `PartsJson` | JSON array of parts (+ optional prior `load_array`) |
| `Status` | e.g. `complete` |
| `LastSuccessfulWatermarkUtc` | Former control watermark |
| `LastSuccessfulLoadDate` | Former control watermark |
| `LastSuccessfulRunId` | Former control watermark |
| `LastSuccessfulRecordCount` | Former control watermark |
| `UpdatedAtUtc` | Last manifest/watermark update |
| `PipelineRunLogSK` | From ADF |
| `PipelineCreatedDate` | UTC |
| `PipelineManifestLoaded` | Downstream flag (default 0) |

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

Upserts `landing.SourceDataManifest` including watermark fields.

### `POST /api/netsuite/overwrite-manifest`

```json
{
  "entity": "transaction",
  "payload": {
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

Legacy key `blob` is still accepted as an alias for `payload`.

## Verify

1. Deploy Function App; grant MI `Key Vault Secrets User` and Azure SQL Entra user / db role for `landing` write.
2. Run DDL script on the target database.
3. Call `data-pull-page` with the sample body; confirm a row in `landing.SourceDataJSON` with `JSONDataObject` containing `records`.
4. Call `data-manifest`; confirm `landing.SourceDataManifest` row with watermark columns populated.
5. Confirm no writes to bronze/control blob containers for these routes.

## Note on downstream OPENJSON

`scripts/load-childlines-from-sourcedatajson.sql` currently treats `JSONDataObject` as a root JSON **array**. With SQL landing, the payload is the full `part_doc` object — child extractors should use `OPENJSON(JSONDataObject, '$.records')` (or a dedicated child-array contract) in a follow-up change.
