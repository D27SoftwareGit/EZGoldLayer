import pyodbc
import sys
from datetime import date, datetime
from decimal import Decimal
from collections import defaultdict

# Start - Insert Connection Information here
# Connect using your local DSN name
conn = pyodbc.connect('DSN=NetSuite;UID=***@***.com;PWD=*****')
cursor = conn.cursor()

sql = pyodbc.connect(
    "DRIVER={ODBC Driver 18 for SQL Server};"
    "SERVER=sql-walton-prod-eus-01.database.windows.net;"
    "DATABASE=sqldb-walton-prod-eus-01;"
    "UID=***;"
    "PWD=***;"
    "Encrypt=yes;"
)
# end - Insert Connection Information here

SUBSIDIARY = 2
BATCH = 300
HEADER_WINDOW = 5000

_process_year = None
_check_progress = None  # (n, m) while a parent/check is running
_print = print


def print(*args, **kwargs):
    year = _process_year
    progress = _check_progress
    if year is None:
        _print(*args, **kwargs)
    elif progress is None:
        _print(year, *args, **kwargs)
    else:
        n, m = progress
        _print(f"{year} - {n} of {m} -", *args, **kwargs)


def in_year(v, year):
    if v is None:
        return False
    if isinstance(v, datetime):
        return v.date().year == year
    if isinstance(v, date):
        return v.year == year
    return str(v).startswith(str(year))


def as_int(v):
    if v is None:
        return None
    return int(float(v))


def int_or_none(v):
    try:
        return as_int(v)
    except (TypeError, ValueError):
        return None


def id_key(v):
    n = int_or_none(v)
    if n is not None:
        return n
    if v is None:
        return None
    return str(v).strip()


def chunks(xs, n):
    for i in range(0, len(xs), n):
        yield xs[i : i + n]


def fetch_header_window(cursor, start, stop):
    return cursor.execute(
        f"""
        SELECT id, type, trandate
        FROM transaction
        WHERE id >= {start} AND id <= {stop}
        """
    ).fetchall()


def read_header_window(cursor, start, stop):
    try:
        return fetch_header_window(cursor, start, stop)
    except Exception as exc:
        if start == stop:
            print("id failed", start, exc, flush=True)
            return []
        mid = (start + stop) // 2
        print("window failed", start, stop, "split", mid, flush=True)
        return read_header_window(cursor, start, mid) + read_header_window(cursor, mid + 1, stop)


def ns_headers(cursor, year):
    lo, hi = cursor.execute("SELECT MIN(id), MAX(id) FROM transaction").fetchone()
    lo, hi = as_int(lo), as_int(hi)
    print("ns id range", lo, hi, flush=True)
    found = defaultdict(set)
    all_ids = set()
    start = lo
    while start <= hi:
        stop = min(start + HEADER_WINDOW - 1, hi)
        rows = read_header_window(cursor, start, stop)
        kept = 0
        for tid, typ, trandate in rows:
            pid = as_int(tid)
            all_ids.add(pid)
            if not in_year(trandate, year):
                continue
            found["" if typ is None else str(typ)].add(pid)
            kept += 1
        print("ns headers", start, stop, "rows", len(rows), "kept", kept, flush=True)
        start = stop + 1
    return found, all_ids


def ns_star_rows(cursor, table, where):
    cur = cursor.execute(f"SELECT * FROM {table} WHERE {where}")
    names = [d[0].lower() for d in cur.description]
    return [{names[i]: row[i] for i in range(len(names))} for row in cur.fetchall()]


def posting_true(value):
    return str(value).strip().upper() in ("T", "TRUE", "1")


def ns_qualifying(cursor, headers):
    all_ids = [i for ids in headers.values() for i in ids]
    lines = set()
    for n, chunk in enumerate(chunks(all_ids, BATCH), 1):
        csv = ",".join(str(x) for x in chunk)
        print("line batch", n, len(chunk), flush=True)
        for rec in ns_star_rows(cursor, "transactionline", f"transaction IN ({csv})"):
            sub = rec.get("subsidiary")
            if sub is None or as_int(sub) != SUBSIDIARY:
                continue
            lines.add((as_int(rec.get("transaction")), as_int(rec.get("id"))))

    accounts = set()
    tal = []
    for n, chunk in enumerate(chunks(all_ids, BATCH), 1):
        csv = ",".join(str(x) for x in chunk)
        print("tal batch", n, len(chunk), flush=True)
        for rec in ns_star_rows(cursor, "transactionaccountingline", f"transaction IN ({csv})"):
            if not posting_true(rec.get("posting")):
                continue
            acct = rec.get("account")
            if acct is None:
                continue
            key = (as_int(rec.get("transaction")), as_int(rec.get("transactionline")))
            if key not in lines:
                continue
            acct_id = as_int(acct)
            accounts.add(acct_id)
            tal.append((key[0], acct_id))

    known = set()
    for n, chunk in enumerate(chunks(sorted(accounts), BATCH), 1):
        csv = ",".join(str(x) for x in chunk)
        print("account batch", n, len(chunk), flush=True)
        for rec in ns_star_rows(cursor, "account", f"id IN ({csv})"):
            known.add(as_int(rec.get("id")))

    qualified = {txn for txn, acct in tal if acct in known}
    out = defaultdict(set)
    for typ, ids in headers.items():
        out[typ] = ids & qualified
    return out


def silver_ids(sql, year):
    print("silver ids", flush=True)
    rows = sql.cursor().execute(
        f"""
        SELECT ISNULL(t.[type], N'') AS typ, t.id
        FROM silver.[transaction] t
        JOIN silver.transactionLine l
          ON l.[transaction] = t.id
         AND l.ETLActiveFlag = 1
         AND l.subsidiary = {SUBSIDIARY}
        JOIN silver.TransactionAccountingLine a
          ON a.[transaction] = t.id
         AND a.transactionline = l.id
         AND a.ETLActiveFlag = 1
         AND a.posting = 'T'
         AND a.account IS NOT NULL
        JOIN silver.Account ac
          ON ac.id = a.account
         AND ac.ETLActiveFlag = 1
        WHERE t.ETLActiveFlag = 1
          AND t.trandate >= '{year}-01-01'
          AND t.trandate < '{year + 1}-01-01'
        GROUP BY t.[type], t.id
        """
    ).fetchall()
    out = defaultdict(set)
    for typ, tid in rows:
        out[str(typ)].add(as_int(tid))
    print("silver rows", len(rows), flush=True)
    return out


def headers_in_silver(sql, ids):
    found = set()
    for chunk in chunks(ids, BATCH):
        csv = ",".join(str(x) for x in chunk)
        for row in sql.cursor().execute(
            f"""
            SELECT id
            FROM silver.[transaction]
            WHERE ETLActiveFlag = 1
              AND id IN ({csv})
            """
        ).fetchall():
            found.add(as_int(row[0]))
    return found


# name, netsuite table, silver table, id column, modified column or None for a full compare
# Same parent list as DQNSSilverVetNumbers.py, including base tables.
PARENTS = [
    ("account", "account", "Account", "id", "lastmodifieddate"),
    ("accountingperiod", "accountingperiod", "AccountingPeriod", "id", "lastmodifieddate"),
    ("approvalstatus", "approvalstatus", "ApprovalStatus", "id", None),
    ("budgetcategory", "budgetcategory", "budgetCategory", "id", None),
    ("budgetlegacy", "budgetlegacy", "budgetLegacy", "id", "lastmodifieddate"),
    ("classification", "classification", "classification", "id", "lastmodifieddate"),
    ("country", "country", "Country", "id", None),
    ("currency", "currency", "currency", "id", "lastmodifieddate"),
    ("currencyrate", "currencyrate", "currencyRate", "id", "lastmodifieddate"),
    ("customer", "customer", "Customer", "id", "lastmodifieddate"),
    ("customlist_closeout_docs", "customlist_closeout_docs", "CUSTOMLIST_CLOSEOUT_DOCS", "id", "created"),
    ("customlist_item_stage", "customlist_item_stage", "CUSTOMLIST_ITEM_STAGE", "id", "created"),
    ("customlist_project_date_milestones", "customlist_project_date_milestones", "CUSTOMLIST_PROJECT_DATE_MILESTONES", "id", "created"),
    ("customlist_task_type_se", "customlist_task_type_se", "CUSTOMLIST_TASK_TYPE_SE", "id", "created"),
    ("customlist_wal_customer_deposits_proj", "customlist_wal_customer_deposits_proj", "CUSTOMLIST_WAL_CUSTOMER_DEPOSITS_PROJ", "id", "created"),
    ("customlist1062", "customlist1062", "CUSTOMLIST1062", "id", "created"),
    ("customrecord_cseg_cust_program", "customrecord_cseg_cust_program", "CUSTOMRECORD_CSEG_CUST_PROGRAM", "id", "created"),
    ("customrecord_customer_program", "customrecord_customer_program", "CUSTOMRECORD_CUSTOMER_PROGRAM", "id", "created"),
    ("customrecord_customer_program_items", "customrecord_customer_program_items", "CUSTOMRECORD_CUSTOMER_PROGRAM_ITEMS", "id", "created"),
    ("customrecord_family_attribute", "customrecord_family_attribute", "CUSTOMRECORD_FAMILY_ATTRIBUTE", "id", "created"),
    ("customrecord_rsm_design_request", "customrecord_rsm_design_request", "CUSTOMRECORD_RSM_DESIGN_REQUEST", "id", "created"),
    ("customrecord_rsm_estimate_request", "customrecord_rsm_estimate_request", "CUSTOMRECORD_RSM_ESTIMATE_REQUEST", "id", "created"),
    ("customrecord_wal_salestax_mapping", "customrecord_wal_salestax_mapping", "CUSTOMRECORD_WAL_SALESTAX_MAPPING", "id", "created"),
    ("deletedrecord", "deletedrecord", "DeletedRecord", "recordid", "deleteddate"),
    ("employee", "employee", "employee", "id", "lastmodifieddate"),
    ("entitystatus", "entitystatus", "EntityStatus", "key", None),
    ("inventorynumber", "inventorynumber", "inventoryNumber", "id", "lastmodifieddate"),
    ("item", "item", "item", "id", "lastmodifieddate"),
    ("job", "job", "job", "id", "lastmodifieddate"),
    ("jobstatus", "jobstatus", "JobStatus", "id", "lastmodifieddate"),
    ("location", "location", "Location", "id", "lastmodifieddate"),
    ("note", "note", "note", "id", "custrecord_lastmodified"),
    ("state", "state", "state", "id", None),
    ("statisticaljournalentry", "statisticaljournalentry", "StatisticalJournalEntry", "id", "lastmodifieddate"),
    ("task", "task", "Task", "id", "lastmodifieddate"),
    ("term", "term", "term", "id", "lastmodifieddate"),
    ("transactionstatus", "transactionstatus", "TransactionStatus", "id", None),
    ("unitstype", "unitstype", "unitsType", "id", "lastmodifieddate"),
    ("workcalendar", "workcalendar", "workCalendar", "id", None),
    ("vendor", "vendor", "Vendor", "id", "lastmodifieddate"),
    ("vendorcategory", "vendorcategory", "VendorCategory", "id", "lastmodifieddate"),
]

# Child date filter. Returns the parent id. One table, no join.
CHILD_PARENTS = [
    ("item", "itemprice", "item", "datelastmodified"),
    ("item", "aggregateitemlocation", "item", "lastmodifieddate"),
    ("inventorynumber", "inventorynumberlocation", "inventorynumber", "lastmodifieddate"),
    ("statisticaljournalentry", "statisticaljournalentryline", "journal", "linelastmodifieddate"),
    ("vendor", "vendorsubsidiaryrelationship", "entity", "lastmodifieddate"),
]


def read_id_window(cursor, table, id_col, mod_col, start, stop):
    cols = id_col if mod_col is None else f"{id_col}, {mod_col}"
    try:
        return cursor.execute(
            f"SELECT {cols} FROM {table} WHERE {id_col} >= {start} AND {id_col} <= {stop}"
        ).fetchall()
    except Exception as exc:
        if start == stop:
            print("id failed", table, start, exc, flush=True)
            return []
        mid = (start + stop) // 2
        print("window failed", table, start, stop, "split", mid, flush=True)
        return read_id_window(cursor, table, id_col, mod_col, start, mid) + read_id_window(
            cursor, table, id_col, mod_col, mid + 1, stop
        )


def ns_parent_ids(cursor, table, id_col, mod_col, year):
    try:
        lo, hi = cursor.execute(f"SELECT MIN({id_col}), MAX({id_col}) FROM {table}").fetchone()
    except Exception as exc:
        print(table, "range failed", exc, flush=True)
        return None
    lo_i, hi_i = int_or_none(lo), int_or_none(hi)
    if lo_i is None or hi_i is None:
        if lo is None or hi is None:
            print(table, "no ids", flush=True)
            return set(), set()
        return ns_string_ids(cursor, table, id_col, mod_col, year)
    lo, hi = lo_i, hi_i
    print(table, "id range", lo, hi, "scope", mod_col or "full", flush=True)
    found = set()
    all_ids = set()
    start = lo
    while start <= hi:
        stop = min(start + HEADER_WINDOW - 1, hi)
        rows = read_id_window(cursor, table, id_col, mod_col, start, stop)
        kept = 0
        for row in rows:
            pid = id_key(row[0])
            if pid is None:
                continue
            all_ids.add(pid)
            if mod_col is not None and not in_year(row[1], year):
                continue
            found.add(pid)
            kept += 1
        print(table, start, stop, "rows", len(rows), "kept", kept, flush=True)
        start = stop + 1
    return found, all_ids


def ns_string_ids(cursor, table, id_col, mod_col, year):
    cols = id_col if mod_col is None else f"{id_col}, {mod_col}"
    print(table, "string ids", "scope", mod_col or "full", flush=True)
    try:
        rows = cursor.execute(f"SELECT {cols} FROM {table}").fetchall()
    except Exception as exc:
        print(table, "string read failed", exc, flush=True)
        return None
    found = set()
    all_ids = set()
    for row in rows:
        pid = id_key(row[0])
        if pid is None:
            continue
        all_ids.add(pid)
        if mod_col is not None and not in_year(row[1], year):
            continue
        found.add(pid)
    print(table, "string rows", len(rows), "kept", len(found), flush=True)
    return found, all_ids


def ns_child_parent_ids(cursor, table, parent_col, mod_col, year):
    found = ns_parent_ids(cursor, table, parent_col, mod_col, year)
    if not found:
        return set()
    scoped, _all_ids = found
    return scoped


def print_silver_only(name, ids):
    print(name, "silver only", len(ids), flush=True)
    for i in sorted(ids, key=str):
        print("silver only", name, i, flush=True)


def id_csv(ids):
    return ",".join(str(i) for i in sorted(ids))


def batched(statement, ids):
    ids = [i for i in ids if isinstance(i, int)]
    if not ids:
        return []
    return [statement.format(ids=id_csv(chunk)) for chunk in chunks(ids, BATCH)]


def delete_statements(gone):
    ids = {name: {i for i in values if isinstance(i, int)} for name, values in gone.items()}
    out = []
    txn = ids.get("transaction", set())
    if txn:
        csv = id_csv(txn)
        out += batched("DELETE FROM silver.transactionLine WHERE [transaction] IN ({ids});", txn)
        out += batched("DELETE FROM silver.TransactionAccountingLine WHERE [transaction] IN ({ids});", txn)
        out += batched("DELETE FROM silver.inventoryAssignment WHERE [transaction] IN ({ids});", txn)
        out += batched(
            "DELETE FROM silver.NextTransactionLineLink WHERE nextdoc IN ({ids}) OR previousdoc IN ({ids});",
            txn,
        )
        out.append(
            "DELETE s FROM silver.transactionBillingAddress AS s "
            "WHERE s.nkey IN (SELECT TRY_CONVERT(int, t.billingaddress) FROM silver.[transaction] AS t "
            f"WHERE t.id IN ({csv}) AND t.billingaddress IS NOT NULL) "
            "AND NOT EXISTS (SELECT 1 FROM silver.[transaction] AS o "
            f"WHERE TRY_CONVERT(int, o.billingaddress) = s.nkey AND o.id NOT IN ({csv}));"
        )
        out.append(
            "DELETE s FROM silver.transactionShippingAddress AS s "
            "WHERE s.nkey IN (SELECT TRY_CONVERT(int, t.shippingaddress) FROM silver.[transaction] AS t "
            f"WHERE t.id IN ({csv}) AND t.shippingaddress IS NOT NULL) "
            "AND NOT EXISTS (SELECT 1 FROM silver.[transaction] AS o "
            f"WHERE TRY_CONVERT(int, o.shippingaddress) = s.nkey AND o.id NOT IN ({csv}));"
        )
        out += batched("DELETE FROM silver.[transaction] WHERE id IN ({ids});", txn)
    item = ids.get("item", set())
    if item:
        csv = id_csv(item)
        out.append(
            "DELETE s FROM silver.ItemVendorPriceLines AS s "
            "WHERE s.itemvendorprice IN (SELECT iv.itemvendorprice FROM silver.itemVendor AS iv "
            f"WHERE iv.item IN ({csv})) "
            "AND NOT EXISTS (SELECT 1 FROM silver.itemVendor AS iv "
            f"WHERE iv.itemvendorprice = s.itemvendorprice AND iv.item NOT IN ({csv}));"
        )
        out.append(
            "DELETE s FROM silver.ItemVendorPrice AS s "
            "WHERE s.id IN (SELECT iv.itemvendorprice FROM silver.itemVendor AS iv "
            f"WHERE iv.item IN ({csv})) "
            "AND NOT EXISTS (SELECT 1 FROM silver.itemVendor AS iv "
            f"WHERE iv.itemvendorprice = s.id AND iv.item NOT IN ({csv}));"
        )
        out += batched("DELETE FROM silver.itemVendor WHERE item IN ({ids});", item)
        out += batched("DELETE FROM silver.itemPrice WHERE item IN ({ids});", item)
        out += batched("DELETE FROM silver.aggregateItemLocation WHERE item IN ({ids});", item)
        out += batched("DELETE FROM silver.item WHERE id IN ({ids});", item)
    inv = ids.get("inventorynumber", set())
    if inv:
        out += batched("DELETE FROM silver.InventoryNumberLocation WHERE inventorynumber IN ({ids});", inv)
        out += batched("DELETE FROM silver.inventoryNumber WHERE id IN ({ids});", inv)
    sje = ids.get("statisticaljournalentry", set())
    if sje:
        out += batched("DELETE FROM silver.StatisticalJournalEntryLine WHERE journal IN ({ids});", sje)
        out += batched("DELETE FROM silver.StatisticalJournalEntry WHERE id IN ({ids});", sje)
    uom = ids.get("unitstype", set())
    if uom:
        out += batched("DELETE FROM silver.unitsTypeUom WHERE unitstype IN ({ids});", uom)
        out += batched("DELETE FROM silver.unitsType WHERE id IN ({ids});", uom)
    cal = ids.get("workcalendar", set())
    if cal:
        out += batched("DELETE FROM silver.workCalendarHoliday WHERE [workcalendar] IN ({ids});", cal)
        out += batched("DELETE FROM silver.workCalendar WHERE [id] IN ({ids});", cal)
    cust = ids.get("customer", set())
    if cust:
        out += batched("DELETE FROM silver.customerCurrencyBalance WHERE customer IN ({ids});", cust)
        out += batched("DELETE FROM silver.Customer WHERE id IN ({ids});", cust)
    vend = ids.get("vendor", set())
    if vend:
        out += batched("DELETE FROM silver.VendorCurrencyBalance WHERE vendor IN ({ids});", vend)
        out += batched("DELETE FROM silver.VendorSubsidiaryRelationship WHERE entity IN ({ids});", vend)
        out += batched("DELETE FROM silver.Vendor WHERE id IN ({ids});", vend)
    handled = {
        "transaction",
        "item",
        "inventorynumber",
        "statisticaljournalentry",
        "unitstype",
        "workcalendar",
        "customer",
        "vendor",
    }
    silver_target = {name: (silver_table, id_col) for name, _ns, silver_table, id_col, _mod in PARENTS}
    for name, values in ids.items():
        if name in handled or not values:
            continue
        silver_table, id_col = silver_target[name]
        out += batched(
            f"DELETE FROM silver.[{silver_table}] WHERE [{id_col}] IN ({{ids}});",
            values,
        )
    return out


def store_orphan_deletes(sql, statements, year):
    sc = sql.cursor()
    sc.execute(
        "DELETE FROM [python].[DQNSSilverOrphanedHeaders] WHERE NetSuiteYear = ?",
        year,
    )
    if statements:
        now = datetime.now()
        sc.executemany(
            "INSERT INTO [python].[DQNSSilverOrphanedHeaders] "
            "(NetSuiteYear, SilverDelete, InsertDate) VALUES (?, ?, ?)",
            [(year, statement, now) for statement in statements],
        )
    sql.commit()
    print("orphan deletes stored", year, len(statements), flush=True)


def print_delete_sql(sql, gone, year):
    print("", flush=True)
    print("silver header deletes", flush=True)
    statements = delete_statements(gone)
    if not statements:
        print("silver header deletes 0", flush=True)
    for statement in statements:
        print(statement, flush=True)
    try:
        store_orphan_deletes(sql, statements, year)
    except Exception as exc:
        print("orphan deletes store failed", exc, flush=True)


def silver_active_ids(sql, table, id_col):
    try:
        rows = sql.cursor().execute(
            f"SELECT [{id_col}] FROM silver.[{table}] WHERE ETLActiveFlag = 1"
        ).fetchall()
    except Exception as exc:
        print(table, "silver failed", exc, flush=True)
        return None
    return {k for k in (id_key(r[0]) for r in rows) if k is not None}


def key_part(v):
    if isinstance(v, str):
        s = v.strip()
        return s or None
    n = int_or_none(v)
    if n is not None:
        return n
    return v


def money_key(v):
    if v is None:
        return Decimal("0.0000")
    return Decimal(str(v)).quantize(Decimal("0.0001"))


def tal_amount_key(row):
    return [(row[0], (key_part(row[1]), key_part(row[2]), money_key(row[3])))]


def tal_amount_rec(rec):
    if not posting_true(rec.get("posting")) or rec.get("account") is None:
        return []
    return [(
        rec.get("transaction"),
        (key_part(rec.get("transactionline")), key_part(rec.get("account")), money_key(rec.get("netamount"))),
    )]


LINK_COLS = ("linktype", "nextdoc", "nextline", "nexttype", "previousdoc", "previousline", "previoustype")


def link_rec(parent_col):
    def take(rec):
        return [(rec.get(parent_col), tuple(key_part(rec.get(col)) for col in LINK_COLS))]
    return take


def grouped_keys(execute, label, query, ids, take):
    found = defaultdict(set)
    if not ids:
        return found
    for n, chunk in enumerate(chunks(sorted(ids), BATCH), 1):
        csv = ",".join(str(i) for i in chunk)
        print("child keys", label, "batch", n, len(chunk), flush=True)
        try:
            rows = execute(query.format(ids=csv)).fetchall()
        except Exception as exc:
            print("child keys failed", label, exc, flush=True)
            return None
        for row in rows:
            for parent, key in take(row):
                parent = int_or_none(parent)
                if parent is None:
                    continue
                found[parent].add(key)
    return found


def field(rec, parent_col, *key_cols):
    return [(rec.get(parent_col), tuple(key_part(rec.get(col)) for col in key_cols))]


def ns_star_grouped(cursor, label, table, where_sql, ids, take):
    found = defaultdict(set)
    if not ids:
        return found
    for n, chunk in enumerate(chunks(sorted(ids), BATCH), 1):
        csv = ",".join(str(i) for i in chunk)
        print("child keys", label, "batch", n, len(chunk), flush=True)
        try:
            rows = ns_star_rows(cursor, table, where_sql.format(ids=csv))
        except Exception as exc:
            print("child keys failed", label, exc, flush=True)
            return None
        for rec in rows:
            for parent, key in take(rec):
                parent = int_or_none(parent)
                if parent is None:
                    continue
                found[parent].add(key)
    return found


def ns_star_grouped_range(cursor, label, table, column, ids, take):
    """Connect collapses inventoryassignment when the filter is IN.
    An id range returns every row, which is what the header scan already does.
    """
    found = defaultdict(set)
    if not ids:
        return found
    ordered = sorted(ids)
    for n, chunk in enumerate(chunks(ordered, BATCH), 1):
        wanted = set(chunk)
        lo, hi = chunk[0], chunk[-1]
        print("child keys", label, "batch", n, len(chunk), "range", lo, hi, flush=True)
        try:
            rows = ns_star_rows(cursor, table, f"{column} >= {lo} AND {column} <= {hi}")
        except Exception as exc:
            print("child keys failed", label, exc, flush=True)
            return None
        print("child keys", label, "batch", n, "rows", len(rows), flush=True)
        for rec in rows:
            for parent, key in take(rec):
                parent = int_or_none(parent)
                if parent not in wanted:
                    continue
                found[parent].add(key)
    return found


def silver_grouped(sql, label, query, ids, take):
    return grouped_keys(sql.cursor().execute, label, query, ids, take)


def mismatched(parent_ids, left, right):
    if left is None or right is None:
        return set()
    return {pid for pid in parent_ids if left.get(pid, set()) != right.get(pid, set())}


def report_keys(label, parent_ids, left, right):
    bad = mismatched(parent_ids, left, right)
    print("child keys", label, "mismatch", len(bad), flush=True)
    return bad


def one(row, parent_at, *key_at):
    return [(row[parent_at], tuple(key_part(row[i]) for i in key_at))]


def transaction_child_mismatch(cursor, sql, parent_ids):
    parent_ids = {i for i in parent_ids if isinstance(i, int)}
    if not parent_ids:
        return set()
    print("child keys transaction parents", len(parent_ids), flush=True)
    bad = set()
    bad |= report_keys(
        "transactionline",
        parent_ids,
        ns_star_grouped(
            cursor,
            "transactionline",
            "transactionline",
            "transaction IN ({ids})",
            parent_ids,
            lambda r: field(r, "transaction", "uniquekey"),
        ),
        silver_grouped(
            sql,
            "silver transactionline",
            "SELECT uniquekey, [transaction] FROM silver.transactionLine WHERE ETLActiveFlag = 1 AND [transaction] IN ({ids})",
            parent_ids,
            lambda r: one(r, 1, 0),
        ),
    )
    bad |= report_keys(
        "transactionaccountingline",
        parent_ids,
        ns_star_grouped(
            cursor,
            "transactionaccountingline",
            "transactionaccountingline",
            "transaction IN ({ids})",
            parent_ids,
            lambda r: field(r, "transaction", "transactionline"),
        ),
        silver_grouped(
            sql,
            "silver transactionaccountingline",
            "SELECT [transaction], transactionline FROM silver.TransactionAccountingLine WHERE ETLActiveFlag = 1 AND [transaction] IN ({ids})",
            parent_ids,
            lambda r: one(r, 0, 1),
        ),
    )
    bad |= report_keys(
        "transactionaccountingline amount",
        parent_ids,
        ns_star_grouped(
            cursor,
            "transactionaccountingline amount",
            "transactionaccountingline",
            "transaction IN ({ids})",
            parent_ids,
            tal_amount_rec,
        ),
        silver_grouped(
            sql,
            "silver transactionaccountingline amount",
            "SELECT [transaction], transactionline, account, netamount "
            "FROM silver.TransactionAccountingLine WHERE ETLActiveFlag = 1 "
            "AND posting = 'T' AND account IS NOT NULL AND [transaction] IN ({ids})",
            parent_ids,
            tal_amount_key,
        ),
    )
    bad |= report_keys(
        "inventoryassignment",
        parent_ids,
        ns_star_grouped_range(
            cursor,
            "inventoryassignment",
            "inventoryassignment",
            "transaction",
            parent_ids,
            lambda r: field(r, "transaction", "id"),
        ),
        silver_grouped(
            sql,
            "silver inventoryassignment",
            "SELECT id, [transaction] FROM silver.inventoryAssignment WHERE ETLActiveFlag = 1 AND [transaction] IN ({ids})",
            parent_ids,
            lambda r: one(r, 1, 0),
        ),
    )
    def silver_link_take(side):
        def take(r):
            key = tuple(key_part(v) for v in r)
            return [(r[side], key)]
        return take
    silver_link_sql = (
        "SELECT linktype, nextdoc, nextline, nexttype, previousdoc, previousline, previoustype "
        "FROM silver.NextTransactionLineLink WHERE {side} IN ({{ids}}) AND ETLActiveFlag = 1"
    )
    ns_links = ns_star_grouped(
        cursor, "nexttransactionlinelink nextdoc", "nexttransactionlinelink",
        "nextdoc IN ({ids})", parent_ids, link_rec("nextdoc"),
    )
    ns_prev = ns_star_grouped(
        cursor, "nexttransactionlinelink previousdoc", "nexttransactionlinelink",
        "previousdoc IN ({ids})", parent_ids, link_rec("previousdoc"),
    )
    sil_links = silver_grouped(
        sql, "silver nexttransactionlinelink nextdoc",
        silver_link_sql.format(side="nextdoc"),
        parent_ids, silver_link_take(1),
    )
    sil_prev = silver_grouped(
        sql, "silver nexttransactionlinelink previousdoc",
        silver_link_sql.format(side="previousdoc"),
        parent_ids, silver_link_take(4),
    )
    if None not in (ns_links, ns_prev, sil_links, sil_prev):
        for pid, keys in ns_prev.items():
            ns_links[pid] |= keys
        for pid, keys in sil_prev.items():
            sil_links[pid] |= keys
        bad |= report_keys("nexttransactionlinelink", parent_ids, ns_links, sil_links)
    bad |= report_keys(
        "transaction address",
        parent_ids,
        ns_star_grouped(
            cursor,
            "transaction address",
            "transaction",
            "id IN ({ids})",
            parent_ids,
            lambda r: field(r, "id", "billingaddress", "shippingaddress"),
        ),
        silver_grouped(
            sql,
            "silver transaction address",
            "SELECT id, billingaddress, shippingaddress FROM silver.[transaction] WHERE ETLActiveFlag = 1 AND id IN ({ids})",
            parent_ids,
            lambda r: one(r, 0, 1, 2),
        ),
    )
    print("child mismatch transaction", len(bad), flush=True)
    shown = sorted(bad)[:50]
    for tid in shown:
        print("child mismatch transaction", tid, flush=True)
    if len(bad) > len(shown):
        print("child mismatch transaction more", len(bad) - len(shown), flush=True)
    return bad


def item_child_mismatch(cursor, sql, parent_ids):
    parent_ids = {i for i in parent_ids if isinstance(i, int)}
    if not parent_ids:
        return set()
    print("child keys item parents", len(parent_ids), flush=True)
    bad = set()
    bad |= report_keys(
        "itemprice",
        parent_ids,
        ns_star_grouped(cursor, "itemprice", "itemprice", "item IN ({ids})", parent_ids, lambda r: field(r, "item", "currencypage", "pricelevelname")),
        silver_grouped(sql, "silver itemprice", "SELECT item, currencypage, pricelevelname FROM silver.itemPrice WHERE ETLActiveFlag = 1 AND item IN ({ids})", parent_ids, lambda r: one(r, 0, 1, 2)),
    )
    bad |= report_keys(
        "aggregateitemlocation",
        parent_ids,
        ns_star_grouped(cursor, "aggregateitemlocation", "aggregateitemlocation", "item IN ({ids})", parent_ids, lambda r: field(r, "item", "location")),
        silver_grouped(sql, "silver aggregateitemlocation", "SELECT item, location FROM silver.aggregateItemLocation WHERE ETLActiveFlag = 1 AND item IN ({ids})", parent_ids, lambda r: one(r, 0, 1)),
    )
    ns_vendor = ns_star_grouped(cursor, "itemvendor", "itemvendor", "item IN ({ids})", parent_ids, lambda r: field(r, "item", "itemvendorprice"))
    sil_vendor = silver_grouped(sql, "silver itemvendor", "SELECT item, itemvendorprice FROM silver.itemVendor WHERE ETLActiveFlag = 1 AND item IN ({ids})", parent_ids, lambda r: one(r, 0, 1))
    bad |= report_keys("itemvendor", parent_ids, ns_vendor, sil_vendor)
    ns_price = ns_star_grouped(
        cursor, "itemvendorprice", "itemvendorprice",
        "id IN (SELECT itemvendorprice FROM itemvendor WHERE item IN ({ids}))",
        parent_ids, lambda r: [(0, (key_part(r.get("id")),))],
    )
    sil_price = silver_grouped(
        sql, "silver itemvendorprice",
        "SELECT v.item, p.id FROM silver.ItemVendorPrice p INNER JOIN silver.itemVendor v ON v.itemvendorprice = p.id AND v.ETLActiveFlag = 1 WHERE p.ETLActiveFlag = 1 AND v.item IN ({ids})",
        parent_ids, lambda r: one(r, 0, 1),
    )
    if ns_vendor is not None and ns_price is not None and sil_price is not None:
        price_ids = {key[0] for key in ns_price.get(0, ())}
        ns_price_by_item = defaultdict(set)
        for item, keys in ns_vendor.items():
            for (price,) in keys:
                if price in price_ids:
                    ns_price_by_item[item].add((price,))
        bad |= report_keys("itemvendorprice", parent_ids, ns_price_by_item, sil_price)
    ns_lines = ns_star_grouped(
        cursor, "itemvendorpricelines", "itemvendorpricelines",
        "itemvendorprice IN (SELECT itemvendorprice FROM itemvendor WHERE item IN ({ids}))",
        parent_ids, lambda r: [(0, (key_part(r.get("id")), key_part(r.get("itemvendorprice"))))],
    )
    sil_lines = silver_grouped(
        sql, "silver itemvendorpricelines",
        "SELECT v.item, l.id, l.itemvendorprice FROM silver.ItemVendorPriceLines l INNER JOIN silver.itemVendor v ON v.itemvendorprice = l.itemvendorprice AND v.ETLActiveFlag = 1 WHERE l.ETLActiveFlag = 1 AND v.item IN ({ids})",
        parent_ids, lambda r: one(r, 0, 1, 2),
    )
    if ns_vendor is not None and ns_lines is not None and sil_lines is not None:
        by_price = defaultdict(set)
        for item, keys in ns_vendor.items():
            for (price,) in keys:
                by_price[price].add(item)
        ns_lines_by_item = defaultdict(set)
        for line_id, price in ns_lines.get(0, ()):
                for item in by_price.get(price, ()):
                    ns_lines_by_item[item].add((line_id, price))
        bad |= report_keys("itemvendorpricelines", parent_ids, ns_lines_by_item, sil_lines)
    print("child mismatch item", len(bad), flush=True)
    return bad


def inventory_child_mismatch(cursor, sql, parent_ids):
    parent_ids = {i for i in parent_ids if isinstance(i, int)}
    if not parent_ids:
        return set()
    bad = report_keys(
        "inventorynumberlocation",
        parent_ids,
        ns_star_grouped(cursor, "inventorynumberlocation", "inventorynumberlocation", "inventorynumber IN ({ids})", parent_ids, lambda r: field(r, "inventorynumber", "location")),
        silver_grouped(sql, "silver inventorynumberlocation", "SELECT inventorynumber, location FROM silver.InventoryNumberLocation WHERE ETLActiveFlag = 1 AND inventorynumber IN ({ids})", parent_ids, lambda r: one(r, 0, 1)),
    )
    print("child mismatch inventorynumber", len(bad), flush=True)
    return bad


def journal_child_mismatch(cursor, sql, parent_ids):
    parent_ids = {i for i in parent_ids if isinstance(i, int)}
    if not parent_ids:
        return set()
    bad = report_keys(
        "statisticaljournalentryline",
        parent_ids,
        ns_star_grouped(cursor, "statisticaljournalentryline", "statisticaljournalentryline", "journal IN ({ids})", parent_ids, lambda r: field(r, "journal", "line")),
        silver_grouped(sql, "silver statisticaljournalentryline", "SELECT journal, line FROM silver.StatisticalJournalEntryLine WHERE ETLActiveFlag = 1 AND journal IN ({ids})", parent_ids, lambda r: one(r, 0, 1)),
    )
    print("child mismatch statisticaljournalentry", len(bad), flush=True)
    return bad


def uom_child_mismatch(cursor, sql, parent_ids):
    parent_ids = {i for i in parent_ids if isinstance(i, int)}
    if not parent_ids:
        return set()
    bad = report_keys(
        "unitstypeuom",
        parent_ids,
        ns_star_grouped(cursor, "unitstypeuom", "unitstypeuom", "unitstype IN ({ids})", parent_ids, lambda r: field(r, "unitstype", "internalid")),
        silver_grouped(sql, "silver unitstypeuom", "SELECT internalid, unitstype FROM silver.unitsTypeUom WHERE ETLActiveFlag = 1 AND unitstype IN ({ids})", parent_ids, lambda r: one(r, 1, 0)),
    )
    print("child mismatch unitstype", len(bad), flush=True)
    return bad


def date_key(v):
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    return key_part(v)


def calendar_child_mismatch(cursor, sql, parent_ids):
    parent_ids = {i for i in parent_ids if isinstance(i, int)}
    if not parent_ids:
        return set()
    bad = report_keys(
        "workcalendarholiday",
        parent_ids,
        ns_star_grouped(
            cursor,
            "workcalendarholiday",
            "workcalendarholiday",
            "workcalendar IN ({ids})",
            parent_ids,
            lambda r: [(r.get("workcalendar"), (date_key(r.get("exceptiondate")),))],
        ),
        silver_grouped(
            sql,
            "silver workcalendarholiday",
            "SELECT workcalendar, exceptiondate FROM silver.workCalendarHoliday WHERE ETLActiveFlag = 1 AND workcalendar IN ({ids})",
            parent_ids,
            lambda r: [(r[0], (date_key(r[1]),))],
        ),
    )
    print("child mismatch workcalendar", len(bad), flush=True)
    return bad


def customer_child_mismatch(cursor, sql, parent_ids):
    parent_ids = {i for i in parent_ids if isinstance(i, int)}
    if not parent_ids:
        return set()
    bad = report_keys(
        "customercurrencybalance",
        parent_ids,
        ns_star_grouped(cursor, "customercurrencybalance", "customercurrencybalance", "customer IN ({ids})", parent_ids, lambda r: field(r, "customer", "currency")),
        silver_grouped(sql, "silver customercurrencybalance", "SELECT customer, currency FROM silver.customerCurrencyBalance WHERE ETLActiveFlag = 1 AND customer IN ({ids})", parent_ids, lambda r: one(r, 0, 1)),
    )
    print("child mismatch customer", len(bad), flush=True)
    return bad


def vendor_child_mismatch(cursor, sql, parent_ids):
    parent_ids = {i for i in parent_ids if isinstance(i, int)}
    if not parent_ids:
        return set()
    bad = set()
    bad |= report_keys(
        "vendorcurrencybalance",
        parent_ids,
        ns_star_grouped(cursor, "vendorcurrencybalance", "vendorcurrencybalance", "vendor IN ({ids})", parent_ids, lambda r: field(r, "vendor", "currency")),
        silver_grouped(sql, "silver vendorcurrencybalance", "SELECT vendor, currency FROM silver.VendorCurrencyBalance WHERE ETLActiveFlag = 1 AND vendor IN ({ids})", parent_ids, lambda r: one(r, 0, 1)),
    )
    bad |= report_keys(
        "vendorsubsidiaryrelationship",
        parent_ids,
        ns_star_grouped(cursor, "vendorsubsidiaryrelationship", "vendorsubsidiaryrelationship", "entity IN ({ids})", parent_ids, lambda r: field(r, "entity", "id", "subsidiary")),
        silver_grouped(sql, "silver vendorsubsidiaryrelationship", "SELECT entity, id, subsidiary FROM silver.VendorSubsidiaryRelationship WHERE ETLActiveFlag = 1 AND entity IN ({ids})", parent_ids, lambda r: one(r, 0, 1, 2)),
    )
    print("child mismatch vendor", len(bad), flush=True)
    return bad


CHILD_KEY_CHECKS = {
    "item": item_child_mismatch,
    "inventorynumber": inventory_child_mismatch,
    "statisticaljournalentry": journal_child_mismatch,
    "unitstype": uom_child_mismatch,
    "workcalendar": calendar_child_mismatch,
    "customer": customer_child_mismatch,
    "vendor": vendor_child_mismatch,
}


def load_ids(sql, by_parent, year):
    sc = sql.cursor()
    sc.execute(
        "DELETE FROM [python].[DQNSSilverDQMismatchedID] WHERE NetSuiteYear = ?",
        year,
    )
    now = datetime.now()
    rows = []
    for name, id_col, ids in by_parent:
        for i in sorted(ids):
            rows.append((year, "N/A", name, id_col, i, now))
    for n, chunk in enumerate(chunks(rows, BATCH), 1):
        sc.executemany(
            "INSERT INTO [python].[DQNSSilverDQMismatchedID] "
            "(NetSuiteYear, SourceTableName, ParentTableName, ParentTableColumn, ParentTableID, InsertDate) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            chunk,
        )
        print("insert batch", n, len(chunk), flush=True)
    sql.commit()
    n = sc.execute(
        "SELECT COUNT(*) FROM [python].[DQNSSilverDQMismatchedID] WHERE NetSuiteYear = ?",
        year,
    ).fetchone()[0]
    print("inserted", year, n, flush=True)
    for name, id_col, ids in by_parent:
        print("queued", name, id_col, len(ids), flush=True)


def review_parents(cursor, sql, year):
    global _check_progress
    queued = []
    silver_only = {}
    extra = defaultdict(set)
    for parent, table, parent_col, mod_col in CHILD_PARENTS:
        extra[parent] |= ns_child_parent_ids(cursor, table, parent_col, mod_col, year)
    total = len(PARENTS)
    for n, (name, ns_table, silver_table, id_col, mod_col) in enumerate(PARENTS, 1):
        _check_progress = (n, total)
        try:
            walked = ns_parent_ids(cursor, ns_table, id_col, mod_col, year)
            if walked is None:
                print(name, "parent walk failed", flush=True)
                continue
            ns, ns_all = walked
            ns |= extra.get(name, set())
            silver = silver_active_ids(sql, silver_table, id_col)
            if silver is None:
                continue
            gap = ns - silver
            print(name, "ns", len(ns), "silver", len(silver), "missing", len(gap), flush=True)
            only = silver - ns_all
            print_silver_only(name, only)
            silver_only[name] = only
            shown = sorted(gap, key=str)[:50]
            for i in shown:
                print("missing", name, i, flush=True)
            if len(gap) > len(shown):
                print("missing", name, "more", len(gap) - len(shown), flush=True)
            checker = CHILD_KEY_CHECKS.get(name)
            both = {i for i in (ns & silver) if isinstance(i, int)}
            child_gap = checker(cursor, sql, both) if checker else set()
            if child_gap:
                print(name, "child mismatch", len(child_gap), flush=True)
                shown_child = sorted(child_gap)[:50]
                for i in shown_child:
                    print("child mismatch", name, i, flush=True)
                if len(child_gap) > len(shown_child):
                    print("child mismatch", name, "more", len(child_gap) - len(shown_child), flush=True)
            gap = gap | child_gap
            ints = {i for i in gap if isinstance(i, int)}
            texts = gap - ints
            if texts:
                print(name, "not queued, non-integer ids", len(texts), flush=True)
            if ints:
                queued.append((name, id_col, ints))
        finally:
            _check_progress = None
    return queued, silver_only


def main(cursor, sql, year):
    year = int(year)
    print("year", year, "subsidiary", SUBSIDIARY, flush=True)
    started = datetime.now()
    ns_by_type, ns_txn_ids = ns_headers(cursor, year)
    ns = ns_qualifying(cursor, ns_by_type)
    silver = silver_ids(sql, year)
    missing = []
    for typ in sorted(set(ns) | set(silver)):
        ns_set = ns.get(typ, set())
        sil_set = silver.get(typ, set())
        gap = sorted(ns_set - sil_set)
        if not gap:
            continue
        print(typ, "ns", len(ns_set), "silver", len(sil_set), "missing", len(gap), flush=True)
        for tid in gap:
            print("missing", typ, tid, flush=True)
        missing.extend(gap)
    missing = sorted(set(missing))
    present = headers_in_silver(sql, missing)
    print("missing ids", len(missing), flush=True)
    print("headers already in silver", len(present), flush=True)
    print("headers not in silver", len(missing) - len(present), flush=True)
    gone = {}
    silver_headers = silver_active_ids(sql, "transaction", "id")
    if silver_headers is not None:
        only = silver_headers - ns_txn_ids
        print_silver_only("transaction", only)
        gone["transaction"] = only
    ns_all = set()
    for ids in ns.values():
        ns_all |= ids
    sil_all = set()
    for ids in silver.values():
        sil_all |= ids
    child_gap = transaction_child_mismatch(cursor, sql, ns_all & sil_all)
    all_txn = set(missing) | child_gap
    queued = [("transaction", "id", all_txn)] if all_txn else []
    parent_queued, parent_only = review_parents(cursor, sql, year)
    queued.extend(parent_queued)
    gone.update(parent_only)
    load_ids(sql, queued, year)
    print_delete_sql(sql, gone, year)
    ended = datetime.now()
    print("", flush=True)
    print("start", started.strftime("%Y-%m-%d %H:%M:%S"), flush=True)
    print("end", ended.strftime("%Y-%m-%d %H:%M:%S"), flush=True)
    print("elapsed", str(ended - started).split(".")[0], flush=True)


def year_of(v):
    if isinstance(v, datetime):
        return v.year
    if isinstance(v, date):
        return v.year
    text = str(v) if v is not None else ""
    if len(text) >= 4 and text[:4].isdigit():
        return int(text[:4])
    return None


def ns_year_bounds(cursor):
    try:
        lo, hi = cursor.execute("SELECT MIN(trandate), MAX(trandate) FROM transaction").fetchone()
        y1, y2 = year_of(lo), year_of(hi)
        if y1 is not None and y2 is not None:
            return y1, y2
    except Exception as exc:
        print("trandate range failed", exc, flush=True)
    id_lo, id_hi = cursor.execute("SELECT MIN(id), MAX(id) FROM transaction").fetchone()
    id_lo, id_hi = as_int(id_lo), as_int(id_hi)
    y1 = y2 = None
    start = id_lo
    while start <= id_hi:
        stop = min(start + HEADER_WINDOW - 1, id_hi)
        for _tid, _typ, trandate in read_header_window(cursor, start, stop):
            y = year_of(trandate)
            if y is None:
                continue
            y1 = y if y1 is None else min(y1, y)
            y2 = y if y2 is None else max(y2, y)
        start = stop + 1
    if y1 is None or y2 is None:
        raise SystemExit("NetSuite transaction has no trandate year")
    return y1, y2


def years_to_run(cursor, year):
    year = int(year)
    if year != -1:
        return [year]
    y1, y2 = ns_year_bounds(cursor)
    print("ns years", y1, y2, flush=True)
    return list(range(y2, y1 - 1, -1))


def entry_year():
    if len(sys.argv) < 2:
        raise SystemExit("Pass the year: python DQNSSilverMissingMismatched.py 2026 or -1")
    try:
        return int(sys.argv[1])
    except ValueError:
        raise SystemExit("Year must be an integer. Example: python DQNSSilverMissingMismatched.py 2026 or -1")


for run_year in years_to_run(cursor, entry_year()):
    _process_year = run_year
    main(cursor, sql, run_year)
    _process_year = None

"""
Queue NetSuite parent ids that Silver does not have, and parent ids that
exist in both when the child keys differ. Replaces the rows for the year
argument in python.DQNSSilverDQMismatchedID and inserts NetSuiteYear,
SourceTableName = N/A,
ParentTableName, ParentTableColumn, and ParentTableID. A run that finds none
clears that year.

Replaces the deprecated find_ns_silver_missing_ids.py.

Transaction grain matches DQNSSilverVetNumbers.py:
  the year argument, line subsidiary 2, posting accounting lines, known account.
A transaction already in Silver is queued when any of these keys differ:
  transactionline.uniquekey
  transactionaccountingline (transaction, transactionline)
  transactionaccountingline posting account and netamount
  inventoryassignment.id
  nexttransactionlinelink, both nextdoc and previousdoc
  billingaddress and shippingaddress on the header

Base tables are included. A modified-date column limits that table to the
year argument. Tables with no date column are compared in full. Their check
is the id. These parents also have children:
  item, inventorynumber, statisticaljournalentry, unitstype, workcalendar,
  customer, vendor.
Child rows that carry a parent id and a modified date add that parent id:
  itemprice, aggregateitemlocation, inventorynumberlocation,
  statisticaljournalentryline, vendorsubsidiaryrelationship.
Parents already in Silver are queued again when these child keys differ:
  item: itemprice, aggregateitemlocation, itemvendor, itemvendorprice,
        itemvendorpricelines
  inventorynumber: inventorynumberlocation
  statisticaljournalentry: statisticaljournalentryline
  unitstype: unitstypeuom
  workcalendar: workcalendarholiday
  customer: customercurrencybalance
  vendor: vendorcurrencybalance, vendorsubsidiaryrelationship

ParentTableID is int. workcalendar has no date column in this repo, so the
id compare is the full table on every year run. Holiday keys are
workcalendar and exceptiondate.
Silver headers whose id is not in NetSuite are printed and not queued.
The script ends by printing, and not running, the Silver DELETE statements
for those headers and their children. Each statement is inserted into
python.DQNSSilverOrphanedHeaders with NetSuiteYear set to the year argument.
A new run replaces that year's rows, including a run that finds none.

NetSuite child reads are SELECT * and columns are read by name.
inventoryassignment is read with transaction >= and transaction <=.
An IN list on that table makes Connect return the transaction id as id
and one row, which does not match the rows SELECT * stored in Silver.
Parent id-range scans stay a column list.
Item vendor price and price lines use a subquery. No joins.
Pass the year or the script stops: python DQNSSilverMissingMismatched.py 2026
-1 runs every year from the maximum NetSuite transaction trandate down to the minimum
(latest years first). Each year is stored on its own. A single year uses that same loop once.
Console lines during a year run are prefixed with that process year.
Parent/check lines also include N of M among PARENTS for that year
(for example: 2021 - 15 of 41 - vendor 959997 964996 rows 4 kept 0).
"""
