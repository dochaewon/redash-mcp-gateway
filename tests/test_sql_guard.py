import pytest

from redash_mcp_gateway.sql_guard import UnsafeSQLError, guard_sql


def ok(sql, **kw):
    return guard_sql(sql, max_rows=100, **kw)


@pytest.mark.parametrize("sql", [
    "SELECT * FROM consultations",
    "select channel, count(*) from consultations group by 1",
    "WITH c AS (SELECT * FROM consultations) SELECT * FROM c",
    "SELECT 1 UNION ALL SELECT 2",
    "SELECT 'DROP TABLE customers' AS harmless_text",
    "-- just a comment\nSELECT id FROM customers",
])
def test_allows_read_only(sql):
    g = ok(sql)
    assert g.sql.startswith("SELECT * FROM (")
    assert g.sql.endswith("LIMIT 100")


@pytest.mark.parametrize("sql", [
    "DELETE FROM customers",
    "UPDATE customers SET name = 'x'",
    "INSERT INTO customers VALUES (1)",
    "DROP TABLE customers",
    "TRUNCATE customers",
    "ALTER TABLE customers ADD COLUMN x int",
    "CREATE TABLE t AS SELECT * FROM customers",
    "SELECT * INTO backup FROM customers",
    "SELECT 1; DROP TABLE customers",
    "SELECT * FROM customers; SELECT * FROM dealers",
    "WITH d AS (DELETE FROM customers RETURNING *) SELECT * FROM d",
    "SELECT pg_sleep(100)",
    "SELECT pg_read_file('/etc/passwd')",
    "GRANT ALL ON customers TO public",
    "COPY customers TO '/tmp/x.csv'",
    "",
])
def test_blocks_writes_and_tricks(sql):
    with pytest.raises(UnsafeSQLError):
        ok(sql)


def test_table_allow_list():
    ok("SELECT * FROM consultations", allowed_tables=["consultations"])
    with pytest.raises(UnsafeSQLError, match="not allowed"):
        ok("SELECT c.*, u.phone FROM consultations c JOIN customers u ON u.id = c.customer_id",
           allowed_tables=["consultations"])


def test_cte_names_are_not_treated_as_tables():
    g = ok("WITH recent AS (SELECT * FROM consultations) SELECT * FROM recent",
           allowed_tables=["consultations"])
    assert g.tables == ["consultations"]


def test_limit_is_enforced_even_if_user_asks_for_more():
    g = guard_sql("SELECT * FROM consultations LIMIT 100000", max_rows=50)
    assert g.sql.endswith("LIMIT 50")
