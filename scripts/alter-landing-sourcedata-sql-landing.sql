/*
  WS-11: Reshape landing.SourceDataJSON / landing.SourceDataManifest for
  NetSuite Function App SQL landing (no Azure Blob columns).

  Target: Azure SQL (or NetSuite EDW) database that hosts schema [landing].
  Safe to re-run: additive ALTERs guarded by COL_LENGTH / OBJECT_ID checks.

  Design:
  - SourceDataJSON.JSONDataObject holds full page part_doc JSON.
  - Queryable page columns on SourceDataJSON: Entity, RunId, PageNumber,
    RecordCount, OffsetValue.
  - SourceDataManifest is the slim infra shape: JSONManifest varchar(max)
    holds run tracking + former control-watermark fields as one document.
  - No JSONManifestContainer / JSONManifestName. No wide Entity/RunId/
    watermark columns on Manifest.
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
        TableObjectsSK      bigint          NOT NULL,
        Entity              nvarchar(256)   NULL,
        RunId               nvarchar(128)   NULL,
        PageNumber          int             NULL,
        RecordCount         int             NULL,
        OffsetValue         int             NULL,
        JSONDataObject      nvarchar(max)   NOT NULL,
        PipelineRunLogSK    bigint          NOT NULL,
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
/* landing.SourceDataManifest (slim infra shape)                        */
/* ------------------------------------------------------------------ */
IF OBJECT_ID(N'landing.SourceDataManifest', N'U') IS NULL
BEGIN
    CREATE TABLE landing.SourceDataManifest
    (
        SourceDataManifestSK   bigint        NOT NULL IDENTITY(1, 1)
            CONSTRAINT PK_landing_SourceDataManifest PRIMARY KEY,
        SourceSystemID         int           NOT NULL,
        TableObjectsSK         bigint        NOT NULL,
        JSONManifest           varchar(max)  NOT NULL,
        PipelineRunLogSK       bigint        NOT NULL,
        PipelineCreatedDate    datetime2(7)  NOT NULL
            CONSTRAINT DF_landing_SourceDataManifest_PipelineCreatedDate
            DEFAULT (SYSUTCDATETIME()),
        PipelineManifestLoaded bit           NOT NULL
            CONSTRAINT DF_landing_SourceDataManifest_PipelineManifestLoaded
            DEFAULT (0)
    );
END
GO

/* Drop unique index that depended on wide RunId before dropping columns */
IF EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID(N'landing.SourceDataManifest')
      AND name = N'UX_landing_SourceDataManifest_Run'
)
    DROP INDEX UX_landing_SourceDataManifest_Run ON landing.SourceDataManifest;
GO

IF OBJECT_ID(N'landing.SourceDataManifest', N'U') IS NOT NULL
BEGIN
    /* Ensure slim JSONManifest column exists */
    IF COL_LENGTH(N'landing.SourceDataManifest', N'JSONManifest') IS NULL
        ALTER TABLE landing.SourceDataManifest ADD JSONManifest varchar(max) NULL;

    IF COL_LENGTH(N'landing.SourceDataManifest', N'PipelineManifestLoaded') IS NULL
        ALTER TABLE landing.SourceDataManifest ADD PipelineManifestLoaded bit NOT NULL
            CONSTRAINT DF_landing_SourceDataManifest_PipelineManifestLoaded_add DEFAULT (0);

    /* Drop blob path columns */
    IF COL_LENGTH(N'landing.SourceDataManifest', N'JSONManifestContainer') IS NOT NULL
        ALTER TABLE landing.SourceDataManifest DROP COLUMN JSONManifestContainer;
    IF COL_LENGTH(N'landing.SourceDataManifest', N'JSONManifestName') IS NOT NULL
        ALTER TABLE landing.SourceDataManifest DROP COLUMN JSONManifestName;
    IF COL_LENGTH(N'landing.SourceDataManifest', N'JSONManifestBlobContainer') IS NOT NULL
        ALTER TABLE landing.SourceDataManifest DROP COLUMN JSONManifestBlobContainer;
    IF COL_LENGTH(N'landing.SourceDataManifest', N'JSONManifestBlobName') IS NOT NULL
        ALTER TABLE landing.SourceDataManifest DROP COLUMN JSONManifestBlobName;

    /* Drop wide tracking/watermark columns if a prior script added them */
    IF COL_LENGTH(N'landing.SourceDataManifest', N'Entity') IS NOT NULL
        ALTER TABLE landing.SourceDataManifest DROP COLUMN Entity;
    IF COL_LENGTH(N'landing.SourceDataManifest', N'RunId') IS NOT NULL
        ALTER TABLE landing.SourceDataManifest DROP COLUMN RunId;
    IF COL_LENGTH(N'landing.SourceDataManifest', N'LoadDate') IS NOT NULL
        ALTER TABLE landing.SourceDataManifest DROP COLUMN LoadDate;
    IF COL_LENGTH(N'landing.SourceDataManifest', N'ExportMode') IS NOT NULL
        ALTER TABLE landing.SourceDataManifest DROP COLUMN ExportMode;
    IF COL_LENGTH(N'landing.SourceDataManifest', N'StartedAtUtc') IS NOT NULL
        ALTER TABLE landing.SourceDataManifest DROP COLUMN StartedAtUtc;
    IF COL_LENGTH(N'landing.SourceDataManifest', N'CompletedAtUtc') IS NOT NULL
        ALTER TABLE landing.SourceDataManifest DROP COLUMN CompletedAtUtc;
    IF COL_LENGTH(N'landing.SourceDataManifest', N'PageCount') IS NOT NULL
        ALTER TABLE landing.SourceDataManifest DROP COLUMN PageCount;
    IF COL_LENGTH(N'landing.SourceDataManifest', N'RecordCount') IS NOT NULL
        ALTER TABLE landing.SourceDataManifest DROP COLUMN RecordCount;
    IF COL_LENGTH(N'landing.SourceDataManifest', N'PartsJson') IS NOT NULL
        ALTER TABLE landing.SourceDataManifest DROP COLUMN PartsJson;
    IF COL_LENGTH(N'landing.SourceDataManifest', N'Status') IS NOT NULL
        ALTER TABLE landing.SourceDataManifest DROP COLUMN Status;
    IF COL_LENGTH(N'landing.SourceDataManifest', N'LastSuccessfulWatermarkUtc') IS NOT NULL
        ALTER TABLE landing.SourceDataManifest DROP COLUMN LastSuccessfulWatermarkUtc;
    IF COL_LENGTH(N'landing.SourceDataManifest', N'LastSuccessfulLoadDate') IS NOT NULL
        ALTER TABLE landing.SourceDataManifest DROP COLUMN LastSuccessfulLoadDate;
    IF COL_LENGTH(N'landing.SourceDataManifest', N'LastSuccessfulRunId') IS NOT NULL
        ALTER TABLE landing.SourceDataManifest DROP COLUMN LastSuccessfulRunId;
    IF COL_LENGTH(N'landing.SourceDataManifest', N'LastSuccessfulRecordCount') IS NOT NULL
        ALTER TABLE landing.SourceDataManifest DROP COLUMN LastSuccessfulRecordCount;
    IF COL_LENGTH(N'landing.SourceDataManifest', N'UpdatedAtUtc') IS NOT NULL
        ALTER TABLE landing.SourceDataManifest DROP COLUMN UpdatedAtUtc;
END
GO
