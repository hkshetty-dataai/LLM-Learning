"""Small reusable database functions for the DAY4 expense CLI."""
import json
import os
import re
from pathlib import Path
from typing import Any

import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import URL, create_engine, text


load_dotenv(Path(__file__).with_name(".env"))

engine = create_engine(
    URL.create(
        drivername="postgresql+psycopg",
        username=os.getenv("DB_USER"),
        password=os.getenv("DB_PASSWORD"),
        host=os.getenv("DB_HOST"),
        port=int(os.getenv("DB_PORT", "5432")),
        database=os.getenv("DB_NAME"),
    ),
    pool_pre_ping=True,
)

ALLOWED_TABLES = {"expenses", "expense_categories", "monthly_budgets"}


def get_expense_schema() -> str:
    """Return the available household expense tables and columns."""
    query = text("""
        SELECT table_name, column_name, data_type, is_nullable
        FROM information_schema.columns
        WHERE table_schema = 'household'
        ORDER BY table_name, ordinal_position
    """)
    with engine.connect() as connection:
        rows = connection.execute(query).mappings().all()
    return json.dumps([dict(row) for row in rows], default=str)


def get_expense_categories() -> str:
    """Return category IDs and names so the model can use real IDs."""
    query = text("""
        SELECT category_id, category_name, description
        FROM household.expense_categories
        ORDER BY category_name
    """)
    with engine.connect() as connection:
        rows = connection.execute(query).mappings().all()
    return json.dumps([dict(row) for row in rows], default=str)


def _clean_single_statement(query: str) -> str:
    if not isinstance(query, str) or not query.strip():
        raise ValueError("A SQL query is required.")
    statement = query.strip()
    if "--" in statement or "/*" in statement or "*/" in statement:
        raise ValueError("SQL comments are not allowed.")
    if statement.endswith(";"):
        statement = statement[:-1].rstrip()
    if ";" in statement:
        raise ValueError("Only one SQL statement is allowed.")
    return statement


def _validate_table_references(statement: str) -> None:
    refs = re.findall(r"\b(?:FROM|JOIN)\s+([a-z_][a-z_0-9]*)\.([a-z_][a-z_0-9]*)", statement, re.I)
    if not refs:
        raise ValueError("Use a fully qualified household table, such as household.expenses.")
    if any(schema.lower() != "household" or table.lower() not in ALLOWED_TABLES for schema, table in refs):
        raise ValueError("Only household.expenses, household.expense_categories, and household.monthly_budgets are allowed.")


def validate_expense_select(query: str, expected_table: str | None = None) -> str:
    """Validate one SELECT limited to the household expense tables."""
    statement = _clean_single_statement(query)
    if not re.match(r"^SELECT\b", statement, re.I):
        raise ValueError("This tool accepts SELECT queries only.")
    if re.search(r"\b(INSERT|UPDATE|DELETE|MERGE|CREATE|DROP|ALTER|TRUNCATE|COPY|CALL|GRANT|REVOKE)\b", statement, re.I):
        raise ValueError("Only read-only SELECT queries are allowed.")
    _validate_table_references(statement)
    if expected_table:
        table_refs = re.findall(
            r"\b(?:FROM|JOIN)\s+household\.([a-z_][a-z_0-9]*)\b", statement, re.I
        )
        if expected_table.lower().split(".", 1)[-1] not in {name.lower() for name in table_refs}:
            raise ValueError(f"The query must read from {expected_table}.")
    return statement


def execute_expense_select(query: str) -> str:
    """Run one read-only SELECT limited to the household expense tables."""
    statement = validate_expense_select(query)
    with engine.connect() as connection:
        with connection.begin():
            connection.execute(text("SET TRANSACTION READ ONLY"))
            result = connection.execute(text(statement))
            rows = [dict(row) for row in result.mappings().all()]
    return json.dumps(rows, default=str)


def execute_expense_select_frame(query: str) -> pd.DataFrame:
    """Return SELECT rows as a dataframe for the Streamlit chat."""
    statement = validate_expense_select(query)
    with engine.connect() as connection:
        with connection.begin():
            connection.execute(text("SET TRANSACTION READ ONLY"))
            return pd.read_sql(text(statement), connection)


def validate_expense_change(
    query: str,
    expected_operation: str | None = None,
    expected_table: str | None = None,
) -> str:
    """Validate one INSERT, UPDATE, or DELETE targeting a single expense table."""
    statement = _clean_single_statement(query)
    match = re.match(
        r"^(INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+household\.(expenses|expense_categories|monthly_budgets)\b",
        statement,
        re.I,
    )
    if not match:
        raise ValueError("Use one INSERT, UPDATE, or DELETE on a household expense table.")
    operation = match.group(1).upper().split()[0]
    if re.search(r"\b(SELECT|JOIN|USING|RETURNING|MERGE|CREATE|DROP|ALTER|TRUNCATE|COPY|CALL|GRANT|REVOKE|DO)\b", statement, re.I):
        raise ValueError("Use a simple single-table change without subqueries or extra SQL clauses.")
    if operation in {"UPDATE", "DELETE"} and not re.search(r"\bWHERE\b", statement, re.I):
        raise ValueError("UPDATE and DELETE need a WHERE clause.")
    # These changes must affect only their target table. DELETE's required FROM
    # is part of its opening clause and does not count as another table read.
    target = match.group(2).lower()
    other_refs = re.findall(r"\b(?:FROM|JOIN)\s+([a-z_][a-z_0-9]*)\.([a-z_][a-z_0-9]*)", statement, re.I)
    if any(schema.lower() != "household" or table.lower() != target for schema, table in other_refs):
        raise ValueError("A write may target only one table at a time.")
    if expected_operation and operation != expected_operation.upper():
        raise ValueError(f"This request requires a {expected_operation} statement.")
    if expected_table and f"household.{target}" != expected_table.lower():
        raise ValueError(f"This request selected {expected_table}; the statement targets household.{target}.")
    return statement


def execute_expense_change(query: str) -> str:
    """Execute one previously reviewed expense-table change."""
    statement = validate_expense_change(query)
    with engine.begin() as connection:
        result = connection.execute(text(statement))
    return f"Committed. {result.rowcount} row(s) affected."
