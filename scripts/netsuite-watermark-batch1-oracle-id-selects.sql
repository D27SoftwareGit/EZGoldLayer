/*
  Batch 1 — Oracle SuiteQL single-table watermark ID discovery.

  No joins. No nested IN (SELECT ...). Loader replaces {WaterMark}.
  Result shape lands in metadata.NetSuiteWaterMarkTableIDs:
    SourceTableName, ParentTableName, ParentTableColumn, ParentTableID

  Address rows return nkey only (ParentTableColumn = nkey).
  Batch 2 resolves those nkeys to transaction ids.
*/

-- transaction (parent)
SELECT 'transaction' SourceTableName, 'transaction' ParentTableName, 'id' ParentTableColumn, id ParentTableID
FROM transaction
WHERE lastmodifieddate >= TO_DATE('{WaterMark}', 'YYYY-MM-DD HH24:MI:SS');

-- transactionline
SELECT 'transactionline' SourceTableName, 'transaction' ParentTableName, 'id' ParentTableColumn, transaction ParentTableID
FROM transactionline
WHERE linelastmodifieddate >= TO_DATE('{WaterMark}', 'YYYY-MM-DD HH24:MI:SS');

-- transactionaccountingline
SELECT 'transactionaccountingline' SourceTableName, 'transaction' ParentTableName, 'id' ParentTableColumn, transaction ParentTableID
FROM transactionaccountingline
WHERE lastmodifieddate >= TO_DATE('{WaterMark}', 'YYYY-MM-DD HH24:MI:SS');

-- nexttransactionlinelink (nextdoc)
SELECT 'nexttransactionlinelink' SourceTableName, 'transaction' ParentTableName, 'id' ParentTableColumn, nextdoc ParentTableID
FROM nexttransactionlinelink
WHERE lastmodifieddate >= TO_DATE('{WaterMark}', 'YYYY-MM-DD HH24:MI:SS');

-- nexttransactionlinelink (previousdoc)
SELECT 'nexttransactionlinelink' SourceTableName, 'transaction' ParentTableName, 'id' ParentTableColumn, previousdoc ParentTableID
FROM nexttransactionlinelink
WHERE lastmodifieddate >= TO_DATE('{WaterMark}', 'YYYY-MM-DD HH24:MI:SS');

-- transactionBillingAddress (nkey only — Batch 1 of two-step)
SELECT 'transactionBillingAddress' SourceTableName, 'transactionBillingAddress' ParentTableName, 'nkey' ParentTableColumn, nkey ParentTableID
FROM transactionBillingAddress
WHERE lastmodifieddate >= TO_DATE('{WaterMark}', 'YYYY-MM-DD HH24:MI:SS');

-- transactionShippingAddress (nkey only — Batch 1 of two-step)
SELECT 'transactionShippingAddress' SourceTableName, 'transactionShippingAddress' ParentTableName, 'nkey' ParentTableColumn, nkey ParentTableID
FROM transactionShippingAddress
WHERE lastmodifieddate >= TO_DATE('{WaterMark}', 'YYYY-MM-DD HH24:MI:SS');

-- item (parent)
SELECT 'item' SourceTableName, 'item' ParentTableName, 'id' ParentTableColumn, id ParentTableID
FROM item
WHERE lastmodifieddate >= TO_DATE('{WaterMark}', 'YYYY-MM-DD HH24:MI:SS');

-- itemprice
SELECT 'itemprice' SourceTableName, 'item' ParentTableName, 'id' ParentTableColumn, item ParentTableID
FROM itemprice
WHERE datelastmodified >= TO_DATE('{WaterMark}', 'YYYY-MM-DD HH24:MI:SS');

-- aggregateitemlocation
SELECT 'aggregateitemlocation' SourceTableName, 'item' ParentTableName, 'id' ParentTableColumn, item ParentTableID
FROM aggregateitemlocation
WHERE lastmodifieddate >= TO_DATE('{WaterMark}', 'YYYY-MM-DD HH24:MI:SS');

-- inventorynumber (parent)
SELECT 'inventorynumber' SourceTableName, 'inventorynumber' ParentTableName, 'id' ParentTableColumn, id ParentTableID
FROM inventorynumber
WHERE lastmodifieddate >= TO_DATE('{WaterMark}', 'YYYY-MM-DD HH24:MI:SS');

-- inventorynumberlocation
SELECT 'inventorynumberlocation' SourceTableName, 'inventorynumber' ParentTableName, 'id' ParentTableColumn, inventorynumber ParentTableID
FROM inventorynumberlocation
WHERE lastmodifieddate >= TO_DATE('{WaterMark}', 'YYYY-MM-DD HH24:MI:SS');

-- statisticaljournalentry (parent)
SELECT 'statisticaljournalentry' SourceTableName, 'statisticaljournalentry' ParentTableName, 'id' ParentTableColumn, id ParentTableID
FROM statisticaljournalentry
WHERE lastmodifieddate >= TO_DATE('{WaterMark}', 'YYYY-MM-DD HH24:MI:SS');

-- statisticaljournalentryline
SELECT 'statisticaljournalentryline' SourceTableName, 'statisticaljournalentry' ParentTableName, 'id' ParentTableColumn, journal ParentTableID
FROM statisticaljournalentryline
WHERE linelastmodifieddate >= TO_DATE('{WaterMark}', 'YYYY-MM-DD HH24:MI:SS');

-- customer (parent)
SELECT 'customer' SourceTableName, 'customer' ParentTableName, 'id' ParentTableColumn, id ParentTableID
FROM customer
WHERE lastmodifieddate >= TO_DATE('{WaterMark}', 'YYYY-MM-DD HH24:MI:SS');

-- vendor (parent)
SELECT 'vendor' SourceTableName, 'vendor' ParentTableName, 'id' ParentTableColumn, id ParentTableID
FROM vendor
WHERE lastmodifieddate >= TO_DATE('{WaterMark}', 'YYYY-MM-DD HH24:MI:SS');

-- vendorsubsidiaryrelationship
SELECT 'vendorsubsidiaryrelationship' SourceTableName, 'vendor' ParentTableName, 'id' ParentTableColumn, entity ParentTableID
FROM vendorsubsidiaryrelationship
WHERE lastmodifieddate >= TO_DATE('{WaterMark}', 'YYYY-MM-DD HH24:MI:SS');
