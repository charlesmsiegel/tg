"""Build and restore legacy SQLite tables for guarded migration tests."""

from functools import partial
from unittest import skipUnless

from django.db import connection, transaction

from tg_schema.schema import format_identifier_sql

sqlite_rebuild_only = skipUnless(
    connection.vendor == "sqlite", "Legacy table reconstruction reads SQLite's sqlite_master."
)
sqlite_rowid_only = skipUnless(
    connection.vendor == "sqlite", "Legacy integer primary keys rely on SQLite rowid allocation."
)


def insert_row(table, **values):
    """Insert fixture values into a SQLite table and return the row ID."""
    column_slots = {f"column_{number}": column for number, column in enumerate(values)}
    columns = ", ".join("{" + slot + "}" for slot in column_slots)
    placeholders = ", ".join(["%s"] * len(values))
    statement = format_identifier_sql(
        connection,
        f"INSERT INTO {{table}} ({columns}) VALUES ({placeholders})",
        table=table,
        **column_slots,
    )
    with connection.cursor() as cursor:
        cursor.execute(statement, list(values.values()))
        return cursor.lastrowid


def rebuild_without_unique_constraint(testcase, *, table, index, constraint_sql):
    # SQLite's schema editor rebuilds from the current model, which still declares
    # the constraint. Start from the test database's existing DDL instead.
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT type, sql FROM sqlite_master WHERE tbl_name = %s AND sql IS NOT NULL",
            [table],
        )
        definitions = cursor.fetchall()
    table_sql = next(sql for kind, sql in definitions if kind == "table")
    index_sql = [sql for kind, sql in definitions if kind == "index"]
    testcase.assertEqual(table_sql.count(constraint_sql), 1)
    legacy_sql = table_sql.replace(constraint_sql, "", 1)
    _rebuild_table(table, index, legacy_sql, index_sql)
    testcase.addCleanup(_rebuild_table, table, index, table_sql, index_sql)


def _rebuild_table(table, index, table_sql, index_sql):
    sql = partial(
        format_identifier_sql, connection, table=table, old_table=f"{table}__old", index=index
    )
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(sql("DROP INDEX IF EXISTS {index}"))
        cursor.execute(sql("ALTER TABLE {table} RENAME TO {old_table}"))
        # Replay the table and index definitions written by Django in this test DB.
        cursor.execute(table_sql)
        cursor.execute(sql("INSERT INTO {table} SELECT * FROM {old_table}"))
        cursor.execute(sql("DROP TABLE {old_table}"))
        for definition in index_sql:
            cursor.execute(definition)
