import pytest

from agent.sql_guard import UnsafeSQL, check


@pytest.mark.parametrize("sql", ["SELECT 1", "with x as (select 1) select * from x", "SELECT 1;",
                                 "SELECT 'drop table' AS s", "-- note\nSELECT 2"])
def test_allows_reads(sql):
    assert check(sql)


@pytest.mark.parametrize("sql", ["DROP TABLE orders", "SELECT 1; DELETE FROM orders", "INSERT INTO x VALUES (1)",
                                 "COPY orders TO 'x.csv'", "SELECT * FROM read_csv('/etc/passwd')", "",
                                 "PRAGMA database_list", "ATTACH 'x.db'"])
def test_blocks_writes_and_files(sql):
    with pytest.raises(UnsafeSQL):
        check(sql)


def test_db_is_read_only_even_if_guard_bypassed(db):
    import duckdb
    with pytest.raises(duckdb.Error):
        db.con.execute("CREATE TABLE t (x INT)")
