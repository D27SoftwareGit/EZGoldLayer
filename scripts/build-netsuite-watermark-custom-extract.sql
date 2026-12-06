/*
  Final watermark extract builder.

  After Batch 1 + Batch 2 have populated metadata.NetSuiteWaterMarkTableIDs,
  queue 300-id SELECT * data pulls into metadata.NetSuiteCustomExtract.

  Reads ParentTableName + ParentTableID where ParentTableColumn = 'id'
  (excludes address nkey staging rows).

  Related-table sets match usp_DQNSSilverCustomExtract for watermark parents:
    transaction, item, inventorynumber, statisticaljournalentry, customer, vendor.
  Does not include unitsType / workCalendar / DQ-only base tables.

  Writes metadata.NetSuiteCustomExtract:
    COUNT_QUERY / SOURCE_QUERY     OpenAccess, unbracketed
    BRONZE_* / SILVER_*            QUOTENAME'd schema/table/column
  Truncates metadata.NetSuiteCustomExtract. WaterMarkTableIDs is kept.
  OpenAccess: unbracketed transaction. 300 ids per parent batch.
  TableObjectsSK from metadata.TableObjects. NULL = SourceTableName mismatch.

  Address SELECT * stays on the address table. The transaction id list is
  in the nkey subquery. ItemVendorPrice / ItemVendorPriceLines same pattern.
*/

DROP TABLE IF EXISTS #custom_extract_ids;
DROP TABLE IF EXISTS #custom_extract_rel;

SET NOCOUNT ON;

IF NOT EXISTS (
    SELECT 1
    FROM metadata.NetSuiteWaterMarkTableIDs
    WHERE ParentTableColumn = 'id'
      AND ParentTableID IS NOT NULL
)
BEGIN
    THROW 50001, 'metadata.NetSuiteWaterMarkTableIDs has no ParentTableColumn=id rows.', 1;
END

TRUNCATE TABLE metadata.NetSuiteCustomExtract;

SELECT DISTINCT
    ParentTableName,
    ParentTableID AS id
INTO #custom_extract_ids
FROM metadata.NetSuiteWaterMarkTableIDs
WHERE ParentTableColumn = 'id'
  AND ParentTableID IS NOT NULL;

CREATE TABLE #custom_extract_rel (
    sort_n int NOT NULL,
    ParentTableName varchar(255) NOT NULL,
    TargetTableName varchar(255) NOT NULL,
    TargetTableColumn varchar(255) NOT NULL,
    count_prefix nvarchar(max) NOT NULL,
    source_prefix varchar(max) NOT NULL,
    close_parens varchar(5) NOT NULL,
    source_suffix varchar(300) NOT NULL,
    sql_suffix varchar(400) NOT NULL
);

/* Same related sets as usp_DQNSSilverCustomExtract sorts 1–23. */
INSERT INTO #custom_extract_rel
    (sort_n, ParentTableName, TargetTableName, TargetTableColumn, count_prefix, source_prefix, close_parens, source_suffix, sql_suffix)
VALUES
(1, 'transaction', 'transaction', 'id',
    'SELECT COUNT(*) FROM transaction WHERE id IN (',
    'SELECT * FROM transaction WHERE id IN (',
    ')',
    ' ORDER BY id',
    ' ORDER BY [id]'),
(2, 'transaction', 'transactionLine', 'transaction',
    'SELECT COUNT(*) FROM transactionline WHERE transaction IN (',
    'SELECT * FROM transactionline WHERE transaction IN (',
    ')',
    ' ORDER BY transaction, uniquekey',
    ' ORDER BY [transaction], [uniquekey]'),
(3, 'transaction', 'TransactionAccountingLine', 'transaction',
    'SELECT COUNT(*) FROM transactionaccountingline WHERE transaction IN (',
    'SELECT * FROM transactionaccountingline WHERE transaction IN (',
    ')',
    ' ORDER BY transaction, transactionline',
    ' ORDER BY [transaction], [transactionline]'),
(4, 'transaction', 'inventoryAssignment', 'transaction',
    'SELECT COUNT(*) FROM inventoryassignment WHERE transaction IN (',
    'SELECT * FROM inventoryassignment WHERE transaction IN (',
    ')',
    ' ORDER BY transaction, id',
    ' ORDER BY [transaction], [id]'),
(5, 'transaction', 'NextTransactionLineLink', 'nextdoc',
    'SELECT COUNT(*) FROM nexttransactionlinelink WHERE nextdoc IN (',
    'SELECT * FROM nexttransactionlinelink WHERE nextdoc IN (',
    ')',
    ' ORDER BY linktype, nextdoc, nextline, nexttype, previousdoc, previousline, previoustype',
    ' ORDER BY [linktype], [nextdoc], [nextline], [nexttype], [previousdoc], [previousline], [previoustype]'),
(6, 'transaction', 'NextTransactionLineLink', 'previousdoc',
    'SELECT COUNT(*) FROM nexttransactionlinelink WHERE previousdoc IN (',
    'SELECT * FROM nexttransactionlinelink WHERE previousdoc IN (',
    ')',
    ' ORDER BY linktype, nextdoc, nextline, nexttype, previousdoc, previousline, previoustype',
    ' ORDER BY [linktype], [nextdoc], [nextline], [nexttype], [previousdoc], [previousline], [previoustype]'),
(7, 'transaction', 'transactionBillingAddress', 'nkey',
    'SELECT COUNT(*) FROM transactionBillingAddress WHERE nkey IN (SELECT billingaddress FROM transaction WHERE billingaddress IS NOT NULL AND id IN (',
    'SELECT * FROM transactionBillingAddress WHERE nkey IN (SELECT billingaddress FROM transaction WHERE billingaddress IS NOT NULL AND id IN (',
    '))',
    ' ORDER BY nkey',
    ' ORDER BY [nkey]'),
(8, 'transaction', 'transactionShippingAddress', 'nkey',
    'SELECT COUNT(*) FROM transactionShippingAddress WHERE nkey IN (SELECT shippingaddress FROM transaction WHERE shippingaddress IS NOT NULL AND id IN (',
    'SELECT * FROM transactionShippingAddress WHERE nkey IN (SELECT shippingaddress FROM transaction WHERE shippingaddress IS NOT NULL AND id IN (',
    '))',
    ' ORDER BY nkey',
    ' ORDER BY [nkey]'),
(9, 'item', 'item', 'id',
    'SELECT COUNT(*) FROM item WHERE id IN (',
    'SELECT * FROM item WHERE id IN (',
    ')',
    ' ORDER BY id',
    ' ORDER BY [id]'),
(10, 'item', 'itemPrice', 'item',
    'SELECT COUNT(*) FROM itemprice WHERE item IN (',
    'SELECT * FROM itemprice WHERE item IN (',
    ')',
    ' ORDER BY item, currencypage, pricelevelname',
    ' ORDER BY [item], [currencypage], [pricelevelname]'),
(11, 'item', 'itemVendor', 'item',
    'SELECT COUNT(*) FROM itemvendor WHERE item IN (',
    'SELECT * FROM itemvendor WHERE item IN (',
    ')',
    ' ORDER BY item, itemvendorprice',
    ' ORDER BY [item], [itemvendorprice]'),
(12, 'item', 'ItemVendorPrice', 'id',
    'SELECT COUNT(*) FROM itemvendorprice WHERE id IN (SELECT itemvendorprice FROM itemvendor WHERE item IN (',
    'SELECT * FROM itemvendorprice WHERE id IN (SELECT itemvendorprice FROM itemvendor WHERE item IN (',
    '))',
    ' ORDER BY id',
    ' ORDER BY [id]'),
(13, 'item', 'aggregateItemLocation', 'item',
    'SELECT COUNT(*) FROM aggregateitemlocation WHERE item IN (',
    'SELECT * FROM aggregateitemlocation WHERE item IN (',
    ')',
    ' ORDER BY item, location',
    ' ORDER BY [item], [location]'),
(14, 'item', 'ItemVendorPriceLines', 'itemvendorprice',
    'SELECT COUNT(*) FROM itemvendorpricelines WHERE itemvendorprice IN (SELECT itemvendorprice FROM itemvendor WHERE item IN (',
    'SELECT * FROM itemvendorpricelines WHERE itemvendorprice IN (SELECT itemvendorprice FROM itemvendor WHERE item IN (',
    '))',
    ' ORDER BY itemvendorprice, id',
    ' ORDER BY [itemvendorprice], [id]'),
(15, 'inventorynumber', 'inventoryNumber', 'id',
    'SELECT COUNT(*) FROM inventorynumber WHERE id IN (',
    'SELECT * FROM inventorynumber WHERE id IN (',
    ')',
    ' ORDER BY id',
    ' ORDER BY [id]'),
(16, 'inventorynumber', 'InventoryNumberLocation', 'inventorynumber',
    'SELECT COUNT(*) FROM inventorynumberlocation WHERE inventorynumber IN (',
    'SELECT * FROM inventorynumberlocation WHERE inventorynumber IN (',
    ')',
    ' ORDER BY inventorynumber, location',
    ' ORDER BY [inventorynumber], [location]'),
(17, 'statisticaljournalentry', 'StatisticalJournalEntry', 'id',
    'SELECT COUNT(*) FROM statisticaljournalentry WHERE id IN (',
    'SELECT * FROM statisticaljournalentry WHERE id IN (',
    ')',
    ' ORDER BY id',
    ' ORDER BY [id]'),
(18, 'statisticaljournalentry', 'StatisticalJournalEntryLine', 'journal',
    'SELECT COUNT(*) FROM statisticaljournalentryline WHERE journal IN (',
    'SELECT * FROM statisticaljournalentryline WHERE journal IN (',
    ')',
    ' ORDER BY journal, lineuniquekey',
    ' ORDER BY [journal], [lineuniquekey]'),
(19, 'customer', 'Customer', 'id',
    'SELECT COUNT(*) FROM customer WHERE id IN (',
    'SELECT * FROM customer WHERE id IN (',
    ')',
    ' ORDER BY id',
    ' ORDER BY [id]'),
(20, 'customer', 'customerCurrencyBalance', 'customer',
    'SELECT COUNT(*) FROM customercurrencybalance WHERE customer IN (',
    'SELECT * FROM customercurrencybalance WHERE customer IN (',
    ')',
    ' ORDER BY customer, currency',
    ' ORDER BY [customer], [currency]'),
(21, 'vendor', 'Vendor', 'id',
    'SELECT COUNT(*) FROM vendor WHERE id IN (',
    'SELECT * FROM vendor WHERE id IN (',
    ')',
    ' ORDER BY id',
    ' ORDER BY [id]'),
(22, 'vendor', 'VendorCurrencyBalance', 'vendor',
    'SELECT COUNT(*) FROM vendorcurrencybalance WHERE vendor IN (',
    'SELECT * FROM vendorcurrencybalance WHERE vendor IN (',
    ')',
    ' ORDER BY vendor, currency',
    ' ORDER BY [vendor], [currency]'),
(23, 'vendor', 'VendorSubsidiaryRelationship', 'entity',
    'SELECT COUNT(*) FROM vendorsubsidiaryrelationship WHERE entity IN (',
    'SELECT * FROM vendorsubsidiaryrelationship WHERE entity IN (',
    ')',
    ' ORDER BY entity, id',
    ' ORDER BY [entity], [id]');

;WITH numbered AS (
    SELECT
        r.sort_n,
        r.TargetTableName,
        r.TargetTableColumn,
        r.count_prefix,
        r.source_prefix,
        r.close_parens,
        r.source_suffix,
        r.sql_suffix,
        p.id,
        ROW_NUMBER() OVER (PARTITION BY r.sort_n ORDER BY p.id) AS rn
    FROM #custom_extract_rel AS r
    INNER JOIN #custom_extract_ids AS p
        ON p.ParentTableName = r.ParentTableName
),
batched AS (
    SELECT
        sort_n,
        TargetTableName,
        TargetTableColumn,
        count_prefix,
        source_prefix,
        close_parens,
        source_suffix,
        sql_suffix,
        id,
        (rn - 1) / 300 AS batch_n
    FROM numbered
),
in_lists AS (
    SELECT
        sort_n,
        TargetTableName,
        TargetTableColumn,
        count_prefix,
        source_prefix,
        close_parens,
        source_suffix,
        sql_suffix,
        batch_n,
        STRING_AGG(CAST(id AS varchar(20)), ',') WITHIN GROUP (ORDER BY id) AS id_csv
    FROM batched
    GROUP BY
        sort_n,
        TargetTableName,
        TargetTableColumn,
        count_prefix,
        source_prefix,
        close_parens,
        source_suffix,
        sql_suffix,
        batch_n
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
    i.TargetTableName,
    o.TableObjectsSK,
    i.TargetTableColumn,
    CONCAT(i.source_prefix, i.id_csv, i.close_parens, i.source_suffix),
    CONCAT(i.count_prefix, i.id_csv, i.close_parens),
    CONCAT('SELECT *', REPLACE(q.scoped_from, '[[schema]]', QUOTENAME('bronze')), i.sql_suffix),
    CONCAT('SELECT COUNT(*) ', QUOTENAME(i.TargetTableName), REPLACE(q.scoped_from, '[[schema]]', QUOTENAME('bronze'))),
    CONCAT('SELECT *', REPLACE(q.scoped_from, '[[schema]]', QUOTENAME('silver')), i.sql_suffix),
    CONCAT('SELECT COUNT(*) ', QUOTENAME(i.TargetTableName), REPLACE(q.scoped_from, '[[schema]]', QUOTENAME('silver')))
FROM in_lists AS i
CROSS APPLY (
    SELECT CASE i.sort_n
        WHEN 7 THEN CONCAT(
            ' FROM [[schema]].', QUOTENAME(i.TargetTableName),
            ' WHERE ', QUOTENAME('nkey'),
            ' IN (SELECT ', QUOTENAME('billingaddress'),
            ' FROM [[schema]].', QUOTENAME('transaction'),
            ' WHERE ', QUOTENAME('billingaddress'), ' IS NOT NULL AND ', QUOTENAME('id'), ' IN (',
            i.id_csv, '))')
        WHEN 8 THEN CONCAT(
            ' FROM [[schema]].', QUOTENAME(i.TargetTableName),
            ' WHERE ', QUOTENAME('nkey'),
            ' IN (SELECT ', QUOTENAME('shippingaddress'),
            ' FROM [[schema]].', QUOTENAME('transaction'),
            ' WHERE ', QUOTENAME('shippingaddress'), ' IS NOT NULL AND ', QUOTENAME('id'), ' IN (',
            i.id_csv, '))')
        WHEN 12 THEN CONCAT(
            ' FROM [[schema]].', QUOTENAME(i.TargetTableName),
            ' WHERE ', QUOTENAME('id'),
            ' IN (SELECT ', QUOTENAME('itemvendorprice'),
            ' FROM [[schema]].', QUOTENAME('itemVendor'),
            ' WHERE ', QUOTENAME('item'), ' IN (',
            i.id_csv, '))')
        WHEN 14 THEN CONCAT(
            ' FROM [[schema]].', QUOTENAME(i.TargetTableName),
            ' WHERE ', QUOTENAME('itemvendorprice'),
            ' IN (SELECT ', QUOTENAME('itemvendorprice'),
            ' FROM [[schema]].', QUOTENAME('itemVendor'),
            ' WHERE ', QUOTENAME('item'), ' IN (',
            i.id_csv, '))')
        ELSE CONCAT(
            ' FROM [[schema]].', QUOTENAME(i.TargetTableName),
            ' WHERE ', QUOTENAME(i.TargetTableColumn), ' IN (',
            i.id_csv, ')')
    END AS scoped_from
) AS q
LEFT JOIN (
    SELECT
        SourceTableName,
        MIN(TableObjectsSK) AS TableObjectsSK
    FROM metadata.TableObjects
    GROUP BY SourceTableName
) AS o
    ON o.SourceTableName = i.TargetTableName
ORDER BY i.sort_n, i.batch_n;

SELECT
    TargetTableName,
    TableObjectsSK,
    COUNT(*) AS batches
FROM metadata.NetSuiteCustomExtract
GROUP BY TargetTableName, TableObjectsSK
ORDER BY CASE WHEN TableObjectsSK IS NULL THEN 0 ELSE 1 END, TargetTableName;

SELECT DISTINCT
    p.ParentTableName
FROM #custom_extract_ids AS p
WHERE NOT EXISTS (
    SELECT 1
    FROM #custom_extract_rel AS r
    WHERE r.ParentTableName = p.ParentTableName
);
