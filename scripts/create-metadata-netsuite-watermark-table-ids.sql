/*
  metadata.NetSuiteWaterMarkTableIDs

  Landing table for Oracle SuiteQL watermark ID discovery (Batch 1 + Batch 2).
  Same logical columns as metadata.NetSuiteCustomExtractID.

  Batch 1 loads parent/child discovery rows (address rows store nkey).
  Batch 2 appends transaction ids resolved from those address nkeys.
  Final extract builder reads ParentTableColumn = 'id' only.
*/

IF OBJECT_ID(N'metadata.NetSuiteWaterMarkTableIDs', N'U') IS NULL
BEGIN
    CREATE TABLE metadata.NetSuiteWaterMarkTableIDs (
        NetSuiteWaterMarkTableIDsSK bigint IDENTITY(1, 1) NOT NULL,
        SourceTableName varchar(255) NULL,
        ParentTableName varchar(255) NULL,
        ParentTableColumn varchar(255) NULL,
        ParentTableID bigint NULL,
        InsertDate datetime2(7) NULL,
        CONSTRAINT PK_NetSuiteWaterMarkTableIDs PRIMARY KEY CLUSTERED (NetSuiteWaterMarkTableIDsSK)
    );
END
GO
