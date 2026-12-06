/*
  Batch 1 builder — queue Oracle-safe watermark ID discovery into
  metadata.NetSuiteCustomExtract.

  Reads metadata.NetSuiteWaterMarkQueries (address rows = nkey-only selects).
  Replaces {WaterMark} with the latest metadata.NetSuiteWaterMark value,
  formatted YYYY-MM-DD HH:MI:SS so it matches TO_DATE(..., 'YYYY-MM-DD HH24:MI:SS').

  Writes metadata.NetSuiteCustomExtract:
    TargetTableName    = SourceTableName from the watermark query
    TargetTableColumn  = ParentTableColumn
    SOURCE_QUERY       = single-table ID SELECT with the date filled in
    COUNT_QUERY        = COUNT(*) with the date filled in
    BRONZE_*           = NULL (discovery only; no bronze/silver data pull yet)
    SILVER_*           = NULL

  Connect runs these SOURCE_QUERY texts and lands rows in
  metadata.NetSuiteWaterMarkTableIDs.

  Truncates metadata.NetSuiteCustomExtract. The watermark query text is kept.
  TableObjectsSK from metadata.TableObjects. NULL = SourceTableName mismatch.

  Next: build-netsuite-watermark-batch2-address-txn-ids.sql
  Then:  build-netsuite-watermark-custom-extract.sql
*/

SET NOCOUNT ON;

DECLARE @WaterMark datetime2(7);
DECLARE @WaterMarkText varchar(19);

SELECT TOP (1)
    @WaterMark = NetSuiteWaterMark
FROM metadata.NetSuiteWaterMark
ORDER BY InsertDate DESC, NetSuiteWaterMarkSK DESC;

IF @WaterMark IS NULL
BEGIN
    THROW 50001, 'metadata.NetSuiteWaterMark has no watermark date.', 1;
END

IF NOT EXISTS (SELECT 1 FROM metadata.NetSuiteWaterMarkQueries)
BEGIN
    THROW 50002, 'metadata.NetSuiteWaterMarkQueries has no query rows.', 1;
END

SET @WaterMarkText = CONVERT(varchar(19), @WaterMark, 120);

TRUNCATE TABLE metadata.NetSuiteCustomExtract;

INSERT INTO metadata.NetSuiteCustomExtract (
    TargetTableName,
    TableObjectsSK,
    TargetTableColumn,
    SOURCE_QUERY,
    COUNT_QUERY,
    BRONZE_SOURCE_QUERY,
    BRONZE_COUNT_QUERY,
    SILVER_SOURCE_QUERY,
    SILVER_COUNT_QUERY
)
SELECT
    q.SourceTableName,
    o.TableObjectsSK,
    q.ParentTableColumn,
    REPLACE(q.SOURCE_QUERY, '{WaterMark}', @WaterMarkText),
    REPLACE(q.COUNT_QUERY, '{WaterMark}', @WaterMarkText),
    NULL,
    NULL,
    NULL,
    NULL
FROM metadata.NetSuiteWaterMarkQueries AS q
LEFT JOIN (
    SELECT
        SourceTableName,
        MIN(TableObjectsSK) AS TableObjectsSK
    FROM metadata.TableObjects
    GROUP BY SourceTableName
) AS o
    ON o.SourceTableName = q.SourceTableName
ORDER BY q.NetSuiteWaterMarkQueriesSK;

SELECT
    @WaterMarkText AS WaterMark,
    TargetTableName,
    TableObjectsSK,
    TargetTableColumn,
    SOURCE_QUERY,
    COUNT_QUERY
FROM metadata.NetSuiteCustomExtract
ORDER BY NetSuiteCustomExtractSK;
