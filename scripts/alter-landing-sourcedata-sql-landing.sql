/*
  WS-11: Reshape landing.SourceDataJSON / landing.SourceDataManifest for
  NetSuite Function App SQL landing (no Azure Blob columns).

  Target: Azure SQL (or NetSuite EDW) database that hosts schema [landing].
  Safe to re-run: additive ALTERs guarded by COL_LENGTH / OBJECT_ID checks.

  Design (locked):
  - SourceDataJSON.JSONDataObject holds full page part_doc JSON (NVARCHAR(MAX)).
  - Queryable page columns: Entity, RunId, PageNumber, RecordCount, OffsetValue.
  - SourceDataManifest holds run tracking + former control-watermark fields.
  - Blob container/name columns are dropped.
*/

SET NOCOUNT ON;
SET XACT_ABORT ON;

IF NOT EXISTS (SELECT 1 FROM sys.schemas WHERE name = N'landing')
    EXEC(N'CREATE SCHEMA landing');
GO

/* ------------------------------------------------------------------ */
/* landing.SourceDataJSON                                               */
/* ------------------------------------------------------------------ */
IF OBJECT_ID(N'landing.SourceDataJSON', N'U') IS NULL
BEGIN
    CREATE TABLE landing.SourceDataJSON
    (
        SourceDataJSONSK    bigint          NOT NULL IDENTITY(1, 1)
            CONSTRAINT PK_landing_SourceDataJSON PRIMARY KEY,
        SourceSystemID      int             NOT NULL,
        TableObjectsSK      int             NOT NULL,
        Entity              nvarchar(256)   NULL,
        RunId               nvarchar(128)   NULL,
        PageNumber          int             NULL,
        RecordCount         int             NULL,
        OffsetValue         int             NULL,
        JSONDataObject      nvarchar(max)   NOT NULL,
        PipelineRunLogSK    bigint          NULL,
        PipelineCreatedDate datetime2(7)    NOT NULL
            CONSTRAINT DF_landing_SourceDataJSON_PipelineCreatedDate
            DEFAULT (SYSUTCDATETIME())
    );
END
GO

IF OBJECT_ID(N'landing.SourceDataJSON', N'U') IS NOT NULL
BEGIN
    IF COL_LENGTH(N'landing.SourceDataJSON', N'Entity') IS NULL
        ALTER TABLE landing.SourceDataJSON ADD Entity nvarchar(256) NULL;
    IF COL_LENGTH(N'landing.SourceDataJSON', N'RunId') IS NULL
        ALTER TABLE landing.SourceDataJSON ADD RunId nvarchar(128) NULL;
    IF COL_LENGTH(N'landing.SourceDataJSON', N'PageNumber') IS NULL
        ALTER TABLE landing.SourceDataJSON ADD PageNumber int NULL;
    IF COL_LENGTH(N'landing.SourceDataJSON', N'RecordCount') IS NULL
        ALTER TABLE landing.SourceDataJSON ADD RecordCount int NULL;
    IF COL_LENGTH(N'landing.SourceDataJSON', N'OffsetValue') IS NULL
        ALTER TABLE landing.SourceDataJSON ADD OffsetValue int NULL;

    /* Drop blob-oriented columns if present */
    IF COL_LENGTH(N'landing.SourceDataJSON', N'JSONBlobContainer') IS NOT NULL
        ALTER TABLE landing.SourceDataJSON DROP COLUMN JSONBlobContainer;
    IF COL_LENGTH(N'landing.SourceDataJSON', N'JSONBlobName') IS NOT NULL
        ALTER TABLE landing.SourceDataJSON DROP COLUMN JSONBlobName;
END
GO

IF OBJECT_ID(N'landing.SourceDataJSON', N'U') IS NOT NULL
AND NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID(N'landing.SourceDataJSON')
      AND name = N'IX_landing_SourceDataJSON_Run_Page'
)
BEGIN
    CREATE INDEX IX_landing_SourceDataJSON_Run_Page
        ON landing.SourceDataJSON (SourceSystemID, TableObjectsSK, RunId, PageNumber);
END
GO

/* ------------------------------------------------------------------ */
/* landing.SourceDataManifest                                           */
/* ------------------------------------------------------------------ */
IF OBJECT_ID(N'landing.SourceDataManifest', N'U') IS NULL
BEGIN
    CREATE TABLE landing.SourceDataManifest
    (
        SourceDataManifestSK        bigint          NOT NULL IDENTITY(1, 1)
            CONSTRAINT PK_landing_SourceDataManifest PRIMARY KEY,
        SourceSystemID              int             NOT NULL,
        TableObjectsSK              int             NOT NULL,
        Entity                      nvarchar(256)   NOT NULL,
        RunId                       nvarchar(128)   NOT NULL,
        LoadDate                    nvarchar(64)    NULL,
        ExportMode                  nvarchar(32)    NULL,
        StartedAtUtc                datetime2(7)    NULL,
        CompletedAtUtc              datetime2(7)    NULL,
        PageCount                   int             NULL,
        RecordCount                 int             NULL,
        PartsJson                   nvarchar(max)   NULL,
        Status                      nvarchar(32)    NULL,
        LastSuccessfulWatermarkUtc  datetime2(7)    NULL,
        LastSuccessfulLoadDate      nvarchar(64)    NULL,
        LastSuccessfulRunId         nvarchar(128)   NULL,
        LastSuccessfulRecordCount   int             NULL,
        UpdatedAtUtc                datetime2(7)    NULL,
        PipelineRunLogSK            bigint          NULL,
        PipelineCreatedDate         datetime2(7)    NOT NULL
            CONSTRAINT DF_landing_SourceDataManifest_PipelineCreatedDate
            DEFAULT (SYSUTCDATETIME()),
        PipelineManifestLoaded      bit             NOT NULL
            CONSTRAINT DF_landing_SourceDataManifest_PipelineManifestLoaded
            DEFAULT (0)
    );
END
GO

IF OBJECT_ID(N'landing.SourceDataManifest', N'U') IS NOT NULL
BEGIN
    IF COL_LENGTH(N'landing.SourceDataManifest', N'Entity') IS NULL
        ALTER TABLE landing.SourceDataManifest ADD Entity nvarchar(256) NULL;
    IF COL_LENGTH(N'landing.SourceDataManifest', N'RunId') IS NULL
        ALTER TABLE landing.SourceDataManifest ADD RunId nvarchar(128) NULL;
    IF COL_LENGTH(N'landing.SourceDataManifest', N'LoadDate') IS NULL
        ALTER TABLE landing.SourceDataManifest ADD LoadDate nvarchar(64) NULL;
    IF COL_LENGTH(N'landing.SourceDataManifest', N'ExportMode') IS NULL
        ALTER TABLE landing.SourceDataManifest ADD ExportMode nvarchar(32) NULL;
    IF COL_LENGTH(N'landing.SourceDataManifest', N'StartedAtUtc') IS NULL
        ALTER TABLE landing.SourceDataManifest ADD StartedAtUtc datetime2(7) NULL;
    IF COL_LENGTH(N'landing.SourceDataManifest', N'CompletedAtUtc') IS NULL
        ALTER TABLE landing.SourceDataManifest ADD CompletedAtUtc datetime2(7) NULL;
    IF COL_LENGTH(N'landing.SourceDataManifest', N'PageCount') IS NULL
        ALTER TABLE landing.SourceDataManifest ADD PageCount int NULL;
    IF COL_LENGTH(N'landing.SourceDataManifest', N'RecordCount') IS NULL
        ALTER TABLE landing.SourceDataManifest ADD RecordCount int NULL;
    IF COL_LENGTH(N'landing.SourceDataManifest', N'PartsJson') IS NULL
        ALTER TABLE landing.SourceDataManifest ADD PartsJson nvarchar(max) NULL;
    IF COL_LENGTH(N'landing.SourceDataManifest', N'Status') IS NULL
        ALTER TABLE landing.SourceDataManifest ADD Status nvarchar(32) NULL;
    IF COL_LENGTH(N'landing.SourceDataManifest', N'LastSuccessfulWatermarkUtc') IS NULL
        ALTER TABLE landing.SourceDataManifest ADD LastSuccessfulWatermarkUtc datetime2(7) NULL;
    IF COL_LENGTH(N'landing.SourceDataManifest', N'LastSuccessfulLoadDate') IS NULL
        ALTER TABLE landing.SourceDataManifest ADD LastSuccessfulLoadDate nvarchar(64) NULL;
    IF COL_LENGTH(N'landing.SourceDataManifest', N'LastSuccessfulRunId') IS NULL
        ALTER TABLE landing.SourceDataManifest ADD LastSuccessfulRunId nvarchar(128) NULL;
    IF COL_LENGTH(N'landing.SourceDataManifest', N'LastSuccessfulRecordCount') IS NULL
        ALTER TABLE landing.SourceDataManifest ADD LastSuccessfulRecordCount int NULL;
    IF COL_LENGTH(N'landing.SourceDataManifest', N'UpdatedAtUtc') IS NULL
        ALTER TABLE landing.SourceDataManifest ADD UpdatedAtUtc datetime2(7) NULL;
    IF COL_LENGTH(N'landing.SourceDataManifest', N'PipelineManifestLoaded') IS NULL
        ALTER TABLE landing.SourceDataManifest ADD PipelineManifestLoaded bit NOT NULL
            CONSTRAINT DF_landing_SourceDataManifest_PipelineManifestLoaded_add DEFAULT (0);

    /* Drop blob-oriented columns if present */
    IF COL_LENGTH(N'landing.SourceDataManifest', N'JSONManifestContainer') IS NOT NULL
        ALTER TABLE landing.SourceDataManifest DROP COLUMN JSONManifestContainer;
    IF COL_LENGTH(N'landing.SourceDataManifest', N'JSONManifestName') IS NOT NULL
        ALTER TABLE landing.SourceDataManifest DROP COLUMN JSONManifestName;
    IF COL_LENGTH(N'landing.SourceDataManifest', N'JSONManifest') IS NOT NULL
        ALTER TABLE landing.SourceDataManifest DROP COLUMN JSONManifest;
    IF COL_LENGTH(N'landing.SourceDataManifest', N'JSONManifestBlobContainer') IS NOT NULL
        ALTER TABLE landing.SourceDataManifest DROP COLUMN JSONManifestBlobContainer;
    IF COL_LENGTH(N'landing.SourceDataManifest', N'JSONManifestBlobName') IS NOT NULL
        ALTER TABLE landing.SourceDataManifest DROP COLUMN JSONManifestBlobName;
END
GO

IF OBJECT_ID(N'landing.SourceDataManifest', N'U') IS NOT NULL
AND NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID(N'landing.SourceDataManifest')
      AND name = N'UX_landing_SourceDataManifest_Run'
)
BEGIN
    CREATE UNIQUE INDEX UX_landing_SourceDataManifest_Run
        ON landing.SourceDataManifest (SourceSystemID, TableObjectsSK, RunId)
        WHERE RunId IS NOT NULL;
END
GO
