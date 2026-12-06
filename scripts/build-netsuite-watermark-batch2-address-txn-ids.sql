/*
  Batch 2 — resolve address nkeys in metadata.NetSuiteWaterMarkTableIDs
  to parent transaction ids.

  Reads nkeys where:
    SourceTableName IN (transactionBillingAddress, transactionShippingAddress)
    ParentTableColumn = 'nkey'
    ParentTableID IS NOT NULL

  Builds 300-id literal IN lists (no joins, no nested SELECT).
  Writes discovery queries into metadata.NetSuiteCustomExtract:

    billing:
      SELECT 'transactionBillingAddress' SourceTableName,
             'transaction' ParentTableName,
             'id' ParentTableColumn,
             id ParentTableID
      FROM transaction
      WHERE billingaddress IN (n1,n2,...);

    shipping:
      SELECT 'transactionShippingAddress' SourceTableName,
             'transaction' ParentTableName,
             'id' ParentTableColumn,
             id ParentTableID
      FROM transaction
      WHERE shippingaddress IN (n1,n2,...);

  Connect runs these and inserts the result rows back into
  metadata.NetSuiteWaterMarkTableIDs as parent transaction ids.

  Truncates metadata.NetSuiteCustomExtract. WaterMarkTableIDs is kept.
  OpenAccess: unbracketed transaction.
  BRONZE_* / SILVER_* = NULL (still ID discovery).

  Prerequisites: Batch 1 discovery loaded into NetSuiteWaterMarkTableIDs.
  Next: build-netsuite-watermark-custom-extract.sql
*/

SET NOCOUNT ON;

IF NOT EXISTS (
    SELECT 1
    FROM metadata.NetSuiteWaterMarkTableIDs
    WHERE SourceTableName IN ('transactionBillingAddress', 'transactionShippingAddress')
      AND ParentTableColumn = 'nkey'
      AND ParentTableID IS NOT NULL
)
BEGIN
    THROW 50001, 'metadata.NetSuiteWaterMarkTableIDs has no address nkey rows for Batch 2.', 1;
END

TRUNCATE TABLE metadata.NetSuiteCustomExtract;

DROP TABLE IF EXISTS #address_nkeys;

SELECT DISTINCT
    SourceTableName,
    ParentTableID AS nkey
INTO #address_nkeys
FROM metadata.NetSuiteWaterMarkTableIDs
WHERE SourceTableName IN ('transactionBillingAddress', 'transactionShippingAddress')
  AND ParentTableColumn = 'nkey'
  AND ParentTableID IS NOT NULL;

;WITH numbered AS (
    SELECT
        SourceTableName,
        nkey,
        ROW_NUMBER() OVER (PARTITION BY SourceTableName ORDER BY nkey) AS rn
    FROM #address_nkeys
),
batched AS (
    SELECT
        SourceTableName,
        nkey,
        (rn - 1) / 300 AS batch_n
    FROM numbered
),
in_lists AS (
    SELECT
        SourceTableName,
        batch_n,
        STRING_AGG(CAST(nkey AS varchar(20)), ',') WITHIN GROUP (ORDER BY nkey) AS nkey_csv
    FROM batched
    GROUP BY SourceTableName, batch_n
)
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
    i.SourceTableName,
    o.TableObjectsSK,
    'id',
    CASE i.SourceTableName
        WHEN 'transactionBillingAddress' THEN CONCAT(
            'SELECT ''transactionBillingAddress'' SourceTableName, ''transaction'' ParentTableName, ''id'' ParentTableColumn, id ParentTableID ',
            'FROM transaction WHERE billingaddress IN (', i.nkey_csv, ')')
        WHEN 'transactionShippingAddress' THEN CONCAT(
            'SELECT ''transactionShippingAddress'' SourceTableName, ''transaction'' ParentTableName, ''id'' ParentTableColumn, id ParentTableID ',
            'FROM transaction WHERE shippingaddress IN (', i.nkey_csv, ')')
    END,
    CASE i.SourceTableName
        WHEN 'transactionBillingAddress' THEN CONCAT(
            'SELECT COUNT(*) FROM transaction WHERE billingaddress IN (', i.nkey_csv, ')')
        WHEN 'transactionShippingAddress' THEN CONCAT(
            'SELECT COUNT(*) FROM transaction WHERE shippingaddress IN (', i.nkey_csv, ')')
    END,
    NULL,
    NULL,
    NULL,
    NULL
FROM in_lists AS i
LEFT JOIN (
    SELECT
        SourceTableName,
        MIN(TableObjectsSK) AS TableObjectsSK
    FROM metadata.TableObjects
    GROUP BY SourceTableName
) AS o
    ON o.SourceTableName = i.SourceTableName
ORDER BY i.SourceTableName, i.batch_n;

SELECT
    TargetTableName,
    TableObjectsSK,
    TargetTableColumn,
    COUNT(*) AS batches
FROM metadata.NetSuiteCustomExtract
GROUP BY TargetTableName, TableObjectsSK, TargetTableColumn
ORDER BY TargetTableName;

SELECT
    TargetTableName,
    TableObjectsSK,
    TargetTableColumn,
    SOURCE_QUERY,
    COUNT_QUERY
FROM metadata.NetSuiteCustomExtract
ORDER BY NetSuiteCustomExtractSK;
