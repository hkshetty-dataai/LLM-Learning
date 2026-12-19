"""Database helpers. All report queries run in PostgreSQL read-only transactions."""
import os
import re

import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import URL, create_engine, text

load_dotenv()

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

              
def list_domains() -> list[str]:
    """Return non-system schemas that contain at least one table or view."""
    query = text("""
        SELECT DISTINCT table_schema
        FROM information_schema.tables
        WHERE table_type IN ('BASE TABLE', 'VIEW')
          AND table_schema NOT IN ('information_schema', 'pg_catalog')
          AND table_schema NOT LIKE 'pg_toast%'
        ORDER BY table_schema
    """)
    with engine.connect() as conn:
        return pd.read_sql(query, conn)["table_schema"].tolist()


def list_tables(schema_name: str) -> list[str]:
    query = text("""
        SELECT table_name FROM information_schema.tables
        WHERE table_schema = :schema_name AND table_type IN ('BASE TABLE', 'VIEW')
        ORDER BY table_name
    """)
    with engine.connect() as conn:
        return pd.read_sql(query, conn, params={"schema_name": schema_name})["table_name"].tolist()


def get_schema(schema_name: str) -> pd.DataFrame:
    """Return columns for every table/view in one selected schema."""
    query = text("""
        SELECT table_name, column_name, data_type, character_maximum_length,
               is_nullable, column_default
        FROM information_schema.columns
        WHERE table_schema = :schema_name
        ORDER BY table_name, ordinal_position
    """)
    with engine.connect() as conn:
        return pd.read_sql(query, conn, params={"schema_name": schema_name})


def get_expense_categories() -> list[str]:
    """Return the category names available for expense classification."""
    query = text("""
        SELECT category_name
        FROM household.expense_categories
        ORDER BY category_name
    """)
    with engine.connect() as conn:
        return pd.read_sql(query, conn)["category_name"].tolist()


def _validate_read_only_select(query: str) -> str:
    if not isinstance(query, str) or not query.strip():
        raise ValueError("A SQL query is required.")
    # Comments cannot be used to hide a second statement or a write operation.
    cleaned = re.sub(r"/\*[\s\S]*?\*/|--[^\r\n]*", " ", query).strip()
    if cleaned.endswith(";"):
        cleaned = cleaned[:-1].rstrip()
    if ";" in cleaned:
        raise ValueError("Only one SQL statement is allowed.")
    if not re.match(r"^SELECT\b", cleaned, flags=re.IGNORECASE):
        raise ValueError("Only SELECT queries are allowed.")
    # PostgreSQL's read-only transaction is the primary safety boundary. This
    # additional check gives a clear error for common mutating SQL keywords.
    if re.search(r"\b(INSERT|UPDATE|DELETE|MERGE|CREATE|DROP|ALTER|TRUNCATE|COPY|CALL|GRANT|REVOKE)\b", cleaned, re.I):
        raise ValueError("Only read-only SELECT queries are allowed.")
    return cleaned


def execute_query(query: str) -> pd.DataFrame:
    safe_query = _validate_read_only_select(query)
    with engine.connect() as conn:
        with conn.begin():
            conn.execute(text("SET TRANSACTION READ ONLY"))
            return pd.read_sql(text(safe_query), conn)


def execute_expense_select(query: str) -> pd.DataFrame:
    """Run a read-only SELECT that references only household expense tables."""
    safe_query = validate_expense_select(query)
    with engine.connect() as conn:
        with conn.begin():
            conn.execute(text("SET TRANSACTION READ ONLY"))
            return pd.read_sql(text(safe_query), conn)


def validate_expense_select(query: str, expected_table: str | None = None) -> str:
    """Validate a read-only household SELECT without executing it."""
    safe_query = _validate_read_only_select(query)
    refs = re.findall(r"\b([a-z_][a-z_0-9]*)\.([a-z_][a-z_0-9]*)\b", safe_query, re.I)
    allowed = {"expense_categories", "expenses", "monthly_budgets"}
    aliases = {
        alias.lower()
        for alias in re.findall(
            r"\b(?:FROM|JOIN)\s+household\.(?:expense_categories|expenses|monthly_budgets)\s+(?:AS\s+)?([a-z_][a-z_0-9]*)",
            safe_query,
            re.I,
        )
        if alias.lower() not in {"where", "join", "on", "order", "group", "limit", "set"}
    }
    table_refs = [
        (schema.lower(), table.lower())
        for schema, table in refs
        if schema.lower() == "household"
    ]
    # Accept both short aliases (e.amount) and three-part references such as
    # household.expenses.amount when the table is part of this query.
    table_qualifiers = aliases | {table for _, table in table_refs}
    invalid_refs = [
        (schema.lower(), table.lower())
        for schema, table in refs
        if schema.lower() not in table_qualifiers and schema.lower() != "household"
    ]
    if not table_refs:
        raise ValueError(
            "Qualify each table with household., such as household.monthly_budgets."
        )
    if invalid_refs or any(table not in allowed for _, table in table_refs):
        invalid_qualifiers = sorted({schema for schema, _ in invalid_refs})
        detail = (
            " Unrecognized qualifier(s): " + ", ".join(invalid_qualifiers) + "."
            if invalid_qualifiers
            else ""
        )
        raise ValueError(
            "Read queries may reference only household.expenses, "
            "household.expense_categories, and household.monthly_budgets." + detail
        )
    if expected_table:
        expected_schema, expected_name = expected_table.lower().split(".", 1)
        if (expected_schema, expected_name) not in set(table_refs):
            raise ValueError(f"This read request selected {expected_table}; the query must include that table.")
    return safe_query


def _validate_expense_statement(query: str) -> str:
    """Allow one simple DML statement against the household expense tables."""
    if not isinstance(query, str) or not query.strip():
        raise ValueError("A SQL statement is required.")
    statement = query.strip()
    # Reject comments, quoted identifiers, and statement chaining before parsing
    # the deliberately small subset of SQL emitted by the expense assistant.
    if "--" in statement or "/*" in statement or "*/" in statement:
        raise ValueError("SQL comments are not allowed.")
    if statement.endswith(";"):
        statement = statement[:-1].rstrip()
    if ";" in statement:
        raise ValueError("Only one SQL statement is allowed.")
    if '"' in statement or "`" in statement:
        raise ValueError("Quoted identifiers are not allowed.")
    if re.search(r"\bcategory_id\s*=\s*-\s*\d+\b", statement, flags=re.IGNORECASE):
        raise ValueError("Negative category IDs are invalid; identify categories by category_name.")

    match = re.match(
        r"^(INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+"
        r"(household\.(?:expense_categories|expenses|monthly_budgets))\b",
        statement,
        flags=re.IGNORECASE,
    )
    if not match:
        raise ValueError(
            "Only INSERT, UPDATE, or DELETE against a household expense table is allowed."
        )
    operation = match.group(1).upper().split()[0]
    is_insert_select = operation == "INSERT" and bool(
        re.search(r"\bSELECT\b", statement, flags=re.IGNORECASE)
    )
    is_delete_lookup = operation == "DELETE" and bool(
        re.search(r"\bSELECT\b", statement, flags=re.IGNORECASE)
    )
    is_update_lookup = operation == "UPDATE" and bool(
        re.search(r"\bSELECT\b", statement, flags=re.IGNORECASE)
    )
    checked_body = re.sub(r"^DELETE\s+FROM\s+", "DELETE ", statement, count=1, flags=re.IGNORECASE)
    forbidden = r"\b(WITH|RETURNING|JOIN|USING|COPY|CALL|DO|CREATE|DROP|ALTER|TRUNCATE|GRANT|REVOKE|MERGE)\b"
    if is_update_lookup:
        # A narrowly scoped join is needed to identify one expense by its
        # category. Other joins remain disallowed.
        statement_without_allowed_join = re.sub(
            r"\bJOIN\s+household\.expense_categories\b",
            "ALLOWED_CATEGORY_SOURCE",
            statement,
            count=1,
            flags=re.IGNORECASE,
        )
        if statement_without_allowed_join == statement:
            raise ValueError("Update lookup may join only household.expense_categories.")
    else:
        statement_without_allowed_join = statement
    checked_body = re.sub(r"^DELETE\s+FROM\s+", "DELETE ", statement_without_allowed_join, count=1, flags=re.IGNORECASE)
    if operation == "DELETE" and re.search(r"\bJOIN\b", statement, re.IGNORECASE):
        raise ValueError(
            "Delete an expense by matching its description in household.expenses; "
            "do not join categories or treat the description as a category name."
        )
    if re.search(forbidden, checked_body, flags=re.IGNORECASE):
        raise ValueError("This SQL uses a clause or command that is not allowed.")
    if is_insert_select:
        if not re.search(r"\bFROM\s+household\.expense_categories\b", statement, re.I):
            raise ValueError("INSERT ... SELECT may read only household.expense_categories.")
        if not re.search(r"\bWHERE\b", statement, re.I):
            raise ValueError("Category lookup must use a specific WHERE condition.")
    elif is_delete_lookup:
        if target_is_not_expenses(match):
            raise ValueError("Lookup deletes are allowed only for household.expenses.")
        if not re.search(
            r"\bWHERE\s+expense_id\s*=\s*\(\s*SELECT\s+expense_id\s+"
            r"FROM\s+household\.expenses\b[\s\S]*?\bORDER\s+BY\s+created_at\s+DESC\s*,\s*"
            r"expense_id\s+DESC\s+LIMIT\s+1\s*\)",
            statement,
            flags=re.IGNORECASE,
        ):
            raise ValueError("Delete lookup must target one newest matching expense by expense_id.")
    elif is_update_lookup:
        target_table = match.group(2).lower()
        if target_table == "household.expenses":
            key_column, timestamp_column = "expense_id", "created_at"
        elif target_table == "household.monthly_budgets":
            key_column, timestamp_column = "budget_id", "budget_month"
        else:
            raise ValueError("Category lookup updates are allowed only for expenses or monthly budgets.")
        alias = r"(?:AS\s+)?[a-z_][a-z_0-9]*"
        lookup_pattern = (
            rf"\bWHERE\s+{key_column}\s*=\s*\(\s*SELECT\s+\w+\.{key_column}\s+"
            rf"FROM\s+{re.escape(target_table)}\s+{alias}\s+"
            rf"ALLOWED_CATEGORY_SOURCE\s+{alias}[\s\S]*?\bWHERE\b[\s\S]*?"
            rf"\bORDER\s+BY\s+\w+\.{timestamp_column}\s+DESC\s*,\s*"
            rf"\w+\.{key_column}\s+DESC\s+LIMIT\s+1\s*\)"
        )
        if not re.search(lookup_pattern, checked_body, flags=re.IGNORECASE):
            raise ValueError(
                f"Update lookup must select one newest matching {target_table.rsplit('.', 1)[-1]} row."
            )
    elif re.search(r"\b(SELECT|FROM)\b", checked_body, flags=re.IGNORECASE):
        raise ValueError("SELECT and FROM are allowed only for category lookup on INSERT.")
    if match.group(1).upper().startswith(("UPDATE", "DELETE")) and not re.search(
        r"\bWHERE\b", statement, flags=re.IGNORECASE
    ):
        raise ValueError("UPDATE and DELETE statements must include a WHERE condition.")
    refs = re.findall(r"\b([a-z_][a-z_0-9]*)\.([a-z_][a-z_0-9]*)\b", statement, re.I)
    aliases = {
        alias.lower()
        for alias in re.findall(
            r"\b(?:FROM|JOIN)\s+household\.(?:expense_categories|expenses|monthly_budgets)\s+(?:AS\s+)?([a-z_][a-z_0-9]*)",
            statement,
            re.I,
        )
        if alias.lower() not in {"where", "join", "on", "order", "group", "limit", "set"}
    }
    permitted = {("household", "expense_categories"), ("household", "expenses"), ("household", "monthly_budgets")}
    if any(
        (schema.lower(), table.lower()) not in permitted and schema.lower() not in aliases
        for schema, table in refs
    ):
        raise ValueError("Only the household expense tables may be referenced.")
    target = (match.group(2).lower().split(".")[-1])
    target_count = sum(1 for schema, table in refs if schema.lower() == "household" and table.lower() == target)
    if target_count < 1 or (target_count != 1 and not (is_delete_lookup or is_update_lookup)):
        raise ValueError("The target table must appear exactly once.")
    if (is_insert_select or is_update_lookup) and any(
        table.lower() not in {"expenses", "monthly_budgets", "expense_categories"}
        for schema, table in refs
        if schema.lower() == "household"
    ):
        raise ValueError("Category lookups may reference only expenses and expense_categories.")
    return statement


def execute_expense_statement(query: str) -> int:
    """Execute a validated, single expense-table change in its own transaction."""
    safe_query = validate_expense_statement(query)
    with engine.begin() as conn:
        result = conn.execute(text(safe_query))
        return result.rowcount


def target_is_not_expenses(match: re.Match[str]) -> bool:
    return match.group(2).lower() != "household.expenses"


def validate_expense_statement(
    query: str,
    expected_operation: str | None = None,
    expected_table: str | None = None,
) -> str:
    """Validate a household expense write without executing it."""
    statement = _validate_expense_statement(query)
    if expected_operation:
        actual_operation = re.match(r"^\s*(INSERT|UPDATE|DELETE)\b", statement, re.I)
        if not actual_operation or actual_operation.group(1).upper() != expected_operation.upper():
            raise ValueError(f"This request requires a {expected_operation} statement.")
    if expected_table:
        target = re.match(
            r"^\s*(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+"
            r"(household\.(?:expense_categories|expenses|monthly_budgets))\b",
            statement,
            flags=re.IGNORECASE,
        )
        if not target or target.group(1).lower() != expected_table.lower():
            raise ValueError(f"This request selected {expected_table}; the statement must modify only that table.")
    return statement
