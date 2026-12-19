"""Streamlit dashboard for household expenses, budgets, and categories."""
from __future__ import annotations

import re
import json
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import pandas as pd
import streamlit as st
from dotenv import load_dotenv
from openai import OpenAI
from pydantic import BaseModel, Field
from sqlalchemy import text
from expense_db_tools import (
    engine,
    execute_expense_change,
    execute_expense_select_frame,
    get_expense_categories,
    validate_expense_change,
    validate_expense_select,
)


load_dotenv(Path(__file__).with_name(".env"))

TABLE_NAMES = {
    "expenses": "household.expenses",
    "categories": "household.expense_categories",
    "budgets": "household.monthly_budgets",
}


def requested_operation(request: str) -> str | None:
    match = re.match(
        r"^\s*(?:(?:please|can you|could you|would you)\s+)*(add|insert|record|create|update|edit|change|delete|remove)\b",
        request,
        re.IGNORECASE,
    )
    if not match:
        return None
    verb = match.group(1).lower()
    if verb in {"delete", "remove"}:
        return "DELETE"
    if verb in {"update", "edit", "change"}:
        return "UPDATE"
    return "INSERT"


def is_read_request(request: str) -> bool:
    return requested_operation(request) is None and bool(
        re.search(
            r"\b(get|show|list|find|display|view|retrieve|fetch|select|sum(?:\s*up)?|sumup|total|summari[sz]e|summary|calculate|count|average|avg|what|which|when|compare|comparison|versus|vs|how\s+much|how\s+many)\b",
            request,
            re.IGNORECASE,
        )
    )


def resolve_target_table(request: str, operation: str | None, read_only: bool = False) -> tuple[str | None, bool]:
    text_value = request.lower()
    explicit = []
    if re.search(r"\b(?:monthly\s+)?budget\s+table\b|\bmonthly_budgets\b", text_value):
        explicit.append("budgets")
    if re.search(r"\b(?:expense\s+)?categor(?:y|ies)\s+table\b|\bexpense_categories\b", text_value):
        explicit.append("categories")
    if re.search(r"\bexpenses?\s+table\b", text_value):
        explicit.append("expenses")
    explicit = list(dict.fromkeys(explicit))
    if read_only and explicit:
        return ("expenses" if "expenses" in explicit else explicit[0]), False
    if len(explicit) == 1:
        return explicit[0], False
    if len(explicit) > 1:
        return None, True

    mentioned = []
    if re.search(r"\bbudgets?\b|\bmonthly_budgets\b", text_value):
        mentioned.append("budgets")
    if re.search(r"\b(?:exp(?:e|a)n[sc]e?s?\s+)?categor(?:y|ies)\b|\bexpense_categories\b", text_value):
        mentioned.append("categories")
    without_category_phrase = re.sub(
        r"\bexp(?:e|a)n[sc]e?s?\s+categor(?:y|ies)\b", "", text_value
    )
    if re.search(r"\bexp(?:e|a)n[sc]e?s?\b|\btransactions?\b|\bpurchases?\b", without_category_phrase):
        mentioned.append("expenses")
    if read_only and mentioned:
        return ("expenses" if "expenses" in mentioned else mentioned[0]), False
    if len(mentioned) == 1:
        return mentioned[0], False
    if len(mentioned) > 1:
        return None, True
    if operation == "INSERT" or operation is None:
        return "expenses", False
    return None, True


class ChatSQL(BaseModel):
    operation: Literal["SELECT", "INSERT", "UPDATE", "DELETE"]
    target_table: Literal[
        "household.expenses",
        "household.expense_categories",
        "household.monthly_budgets",
    ]
    sql: str = Field(min_length=1)
    summary: str = Field(min_length=1)


st.set_page_config(
    page_title="Household Spend | Expense dashboard",
    page_icon="💸",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
    :root { color-scheme: light; }
    .stApp { background: #f5f7f8; color: #202b33; }
    [data-testid="stAppViewContainer"], [data-testid="stMain"], [data-testid="stSidebar"] { color: #202b33; }
    h1, h2, h3, p, label, [data-testid="stWidgetLabel"] p, [data-testid="stCaptionContainer"] { color: #202b33 !important; }
    input, textarea, [data-baseweb="select"] > div, [data-baseweb="popover"], [data-baseweb="menu"], [role="option"] {
      background: #fff !important; color: #202b33 !important; -webkit-text-fill-color: #202b33 !important;
      border-color: #c6d0d5 !important; opacity: 1 !important;
    }
    input::placeholder, textarea::placeholder { color: #5c6970 !important; -webkit-text-fill-color: #5c6970 !important; opacity: 1 !important; }
    [role="option"]:hover, [role="option"][aria-selected="true"] { background: #e4f1ec !important; color: #173b2c !important; }
    [data-testid="stChatInput"], [data-testid="stChatInput"] > div, [data-testid="stChatInput"] textarea {
      background: #fff !important; color: #202b33 !important; -webkit-text-fill-color: #202b33 !important; caret-color: #176b48 !important;
    }
    [data-testid="stChatMessage"], [data-testid="stForm"] { background: #fff; color: #202b33; border: 1px solid #dce3e6; border-radius: 8px; }
    [data-testid="stForm"] { padding: 1rem; }
    .hero { padding: 1.25rem 1.5rem; border-radius: 10px; color: #fff; background: #174e3b; margin-bottom: 1rem; }
    .hero h1, .hero p { color: #fff !important; margin: 0; }
    .hero p { margin-top: .4rem; }
    div[data-testid="stMetric"] { background: #fff; border: 1px solid #dce3e6; padding: .8rem; border-radius: 8px; }
    div[data-testid="stMetricLabel"] p, .section-note { color: #4c5a61 !important; }
    .suggestion { background: #fff; border: 1px solid #dce3e6; border-left: 4px solid #23845a; border-radius: 6px; padding: .75rem; margin: .4rem 0; color: #202b33; }
    .over { border-left-color: #b54735; }
    .stButton > button[kind="primary"] { background: #176b48; border-color: #176b48; color: #fff; }
    </style>
    """,
    unsafe_allow_html=True,
)


def read_frame(query: str, params: dict[str, Any] | None = None) -> pd.DataFrame:
    with engine.connect() as connection:
        return pd.read_sql(text(query), connection, params=params or {})


def run_write(query: str, params: dict[str, Any]) -> int:
    with engine.begin() as connection:
        result = connection.execute(text(query), params)
        return result.rowcount


def generate_chat_sql(
    client: OpenAI,
    request: str,
    operation: str | None,
    read_only: bool,
    target_table: str,
    conversation: list[dict[str, Any]],
) -> ChatSQL:
    metadata = read_frame(
        """SELECT table_name, column_name, data_type, is_nullable
           FROM information_schema.columns
           WHERE table_schema='household'
           ORDER BY table_name, ordinal_position"""
    )
    categories = [row["category_name"] for row in json.loads(get_expense_categories())]
    selected_table = TABLE_NAMES[target_table]
    action = "SELECT" if read_only else (operation or "one appropriate write operation")
    history = "\n".join(
        f"{message['role']}: {message['content']}"
        for message in conversation[-12:]
        if isinstance(message.get("content"), str)
    )
    prompt = f"""
Return exactly one JSON object with keys operation, target_table, sql, summary.
The operation must be {action}; the selected target table is {selected_table}.
Use only the schema below. Fully qualify every table reference. Never write to
more than the selected target table. For SELECT, generate one read-only query.
For INSERT, UPDATE, or DELETE, generate exactly one statement and use a specific
WHERE clause for UPDATE and DELETE. Do not use comments, multiple statements,
DDL, or permission changes. For an expense insert, select an existing category
by category_name and fall back to Miscellaneous when no category fits. For
budget comparisons, SELECT may read expenses, categories, and budgets together.
The summary should explain the operation without claiming it has run or
inventing query-result values. Return JSON only, without markdown.

Schema:
{metadata.to_string(index=False)}

Existing categories:
{", ".join(categories)}

User request:
{request}

Recent conversation for references such as 'that expense':
{history}
"""
    response = client.responses.create(model="gpt-5.6", input=prompt)
    output = response.output_text.strip()
    output = re.sub(r"^```(?:json)?\s*|\s*```$", "", output, flags=re.IGNORECASE).strip()
    return ChatSQL.parse_raw(output)


def month_bounds() -> tuple[date, date, date]:
    frame = read_frame(
        """
        SELECT date_trunc('month', CURRENT_DATE)::date AS current_start,
               (date_trunc('month', CURRENT_DATE) + interval '1 month')::date AS next_start,
               (date_trunc('month', CURRENT_DATE) - interval '1 month')::date AS previous_start
        """
    )
    row = frame.iloc[0]
    return row["current_start"], row["next_start"], row["previous_start"]


def load_categories() -> pd.DataFrame:
    return read_frame(
        """
        SELECT category_id, category_name, description, created_at
        FROM household.expense_categories
        ORDER BY category_name
        """
    )


def load_current_expenses(current_start: date, next_start: date) -> pd.DataFrame:
    return read_frame(
        """
        SELECT e.expense_id, e.expense_date, c.category_name, e.category_id,
               e.amount, e.description, e.payment_method, e.vendor_name
        FROM household.expenses AS e
        JOIN household.expense_categories AS c ON c.category_id = e.category_id
        WHERE e.expense_date >= :current_start AND e.expense_date < :next_start
        ORDER BY e.expense_date DESC, e.expense_id DESC
        """,
        {"current_start": current_start, "next_start": next_start},
    )


def load_comparison(current_start: date, next_start: date, previous_start: date) -> pd.DataFrame:
    expenses = read_frame(
        """
        SELECT c.category_id, c.category_name,
               COALESCE(SUM(e.amount) FILTER (
                   WHERE e.expense_date >= :current_start AND e.expense_date < :next_start
               ), 0) AS current_spend,
               COALESCE(SUM(e.amount) FILTER (
                   WHERE e.expense_date >= :previous_start AND e.expense_date < :current_start
               ), 0) AS previous_spend
        FROM household.expense_categories AS c
        LEFT JOIN household.expenses AS e
          ON e.category_id = c.category_id
         AND e.expense_date >= :previous_start
         AND e.expense_date < :next_start
        GROUP BY c.category_id, c.category_name
        ORDER BY c.category_name
        """,
        {
            "current_start": current_start,
            "next_start": next_start,
            "previous_start": previous_start,
        },
    )
    budgets = read_frame(
        """
        SELECT category_id, budget_amount
        FROM household.monthly_budgets
        WHERE budget_month = :current_start
        """,
        {"current_start": current_start},
    )
    comparison = expenses.merge(budgets, how="left", on="category_id")
    comparison["budget_amount"] = pd.to_numeric(comparison["budget_amount"], errors="coerce")
    comparison["current_spend"] = pd.to_numeric(comparison["current_spend"], errors="coerce").fillna(0)
    comparison["previous_spend"] = pd.to_numeric(comparison["previous_spend"], errors="coerce").fillna(0)
    comparison["change"] = comparison["current_spend"] - comparison["previous_spend"]
    comparison["change_percent"] = comparison.apply(
        lambda row: ((row["change"] / row["previous_spend"]) * 100)
        if row["previous_spend"] else (0.0 if row["current_spend"] == 0 else None),
        axis=1,
    )
    comparison["remaining_budget"] = comparison["budget_amount"] - comparison["current_spend"]
    comparison["status"] = comparison.apply(
        lambda row: "Over budget" if pd.notna(row["budget_amount"]) and row["current_spend"] > row["budget_amount"]
        else "Under budget" if pd.notna(row["budget_amount"])
        else "No budget set",
        axis=1,
    )
    return comparison


def money(value: Any) -> str:
    if value is None or pd.isna(value):
        return "—"
    return f"${float(value):,.2f}"


def total(frame: pd.DataFrame, column: str) -> float:
    return float(pd.to_numeric(frame[column], errors="coerce").fillna(0).sum()) if column in frame else 0.0


def current_month_default(current_start: date, next_start: date) -> date:
    local_today = date.today()
    return min(max(local_today, current_start), next_start - timedelta(days=1))


def render_suggestions(comparison: pd.DataFrame) -> None:
    st.subheader("What changed and what to consider")
    if comparison.empty:
        st.info("Add categories and expenses to see month-over-month suggestions.")
        return
    overspent = comparison[comparison["status"] == "Over budget"].sort_values("remaining_budget")
    improved = comparison[
        (comparison["previous_spend"] > 0)
        & (comparison["current_spend"] < comparison["previous_spend"])
    ].sort_values("change")
    increased = comparison[
        (comparison["current_spend"] > comparison["previous_spend"])
        & (comparison["current_spend"] > 0)
    ].sort_values("change", ascending=False)

    if not overspent.empty:
        for _, row in overspent.head(3).iterrows():
            st.markdown(
                f"<div class='suggestion over'><strong>{row['category_name']} is over budget by "
                f"{money(-row['remaining_budget'])}.</strong> Review the largest purchases in this category "
                "or adjust the planned budget if the increase is expected.</div>",
                unsafe_allow_html=True,
            )
    if not improved.empty:
        row = improved.iloc[0]
        reduction = row["previous_spend"] - row["current_spend"]
        st.markdown(
            f"<div class='suggestion'><strong>{row['category_name']} improved the most.</strong> "
            f"Spending is down {money(reduction)} from last month.</div>",
            unsafe_allow_html=True,
        )
    if not increased.empty:
        row = increased.iloc[0]
        st.markdown(
            f"<div class='suggestion over'><strong>{row['category_name']} increased the most.</strong> "
            f"Spending rose by {money(row['change'])} from last month. Check the transactions below to see what drove it.</div>",
            unsafe_allow_html=True,
        )
    if overspent.empty and increased.empty:
        st.markdown(
            "<div class='suggestion'><strong>Spending is steady or lower across tracked categories.</strong> "
            "Keep monitoring categories with a budget set.</div>",
            unsafe_allow_html=True,
        )
    if comparison["previous_spend"].sum() == 0:
        st.caption("There are no recorded expenses for the previous month, so improvement comparisons are limited.")


def show_overview(current_start: date, next_start: date, previous_start: date) -> None:
    current = load_current_expenses(current_start, next_start)
    comparison = load_comparison(current_start, next_start, previous_start)
    current_total = total(current, "amount")
    previous_total = total(comparison, "previous_spend")
    budget_total = total(comparison, "budget_amount")
    delta = current_total - previous_total

    st.markdown(
        "<div class='hero'><h1>Your household spending, in one clear view</h1>"
        "<p>Track this month, adjust your plan, and spot category changes before they surprise you.</p></div>",
        unsafe_allow_html=True,
    )
    month_label = pd.Timestamp(current_start).strftime("%B %Y")
    st.caption(f"Showing {month_label} · Previous month: {pd.Timestamp(previous_start).strftime('%B %Y')}")
    cols = st.columns(4)
    cols[0].metric("Spent this month", money(current_total), f"{money(delta)} vs previous month")
    cols[1].metric("Previous month", money(previous_total))
    cols[2].metric("Planned budgets", money(budget_total))
    remaining = budget_total - current_total
    cols[3].metric("Budget remaining", money(remaining), "Across categories with a budget")

    st.divider()
    left, right = st.columns([1.35, 1])
    with left:
        st.subheader("Spend by category")
        chart_data = comparison.set_index("category_name")[["previous_spend", "current_spend", "budget_amount"]]
        chart_data.columns = ["Previous month", "This month", "Budget"]
        st.bar_chart(chart_data, color=["#9eb7c5", "#178477", "#e7ab62"], height=320)
    with right:
        st.subheader("At a glance")
        over_count = int((comparison["status"] == "Over budget").sum())
        improved_count = int(
            ((comparison["previous_spend"] > comparison["current_spend"]) & (comparison["previous_spend"] > 0)).sum()
        )
        st.metric("Categories over budget", over_count)
        st.metric("Categories spending less", improved_count)
        st.markdown(
            "<p class='section-note'>Budget status uses this month’s recorded expenses and the budget for this month.</p>",
            unsafe_allow_html=True,
        )
    render_suggestions(comparison)


def show_expenses(current_start: date, next_start: date, categories: pd.DataFrame) -> None:
    st.header("Expense records")
    st.markdown("<p class='section-note'>Add, correct, or remove transactions dated in the current month.</p>", unsafe_allow_html=True)
    expenses = load_current_expenses(current_start, next_start)
    if categories.empty:
        st.warning("Create an expense category before recording expenses.")
        return

    with st.expander("＋ Add an expense", expanded=True):
        with st.form("add_expense", clear_on_submit=True):
            a, b, c = st.columns(3)
            category_lookup = dict(zip(categories["category_name"], categories["category_id"]))
            category_name = a.selectbox("Category", list(category_lookup))
            expense_date = b.date_input("Date", value=current_month_default(current_start, next_start), min_value=current_start, max_value=next_start - timedelta(days=1))
            amount = c.number_input("Amount", min_value=0.0, step=1.0, format="%.2f")
            description = st.text_input("What was this for?", placeholder="Weekly groceries")
            d, e = st.columns(2)
            payment_method = d.text_input("Payment method", placeholder="Credit Card")
            vendor_name = e.text_input("Vendor", placeholder="Store or provider")
            submitted = st.form_submit_button("Save expense", type="primary")
        if submitted:
            if amount < 0:
                st.error("Amount cannot be negative.")
            else:
                run_write(
                    """INSERT INTO household.expenses
                       (category_id, expense_date, amount, description, payment_method, vendor_name)
                       VALUES (:category_id, :expense_date, :amount, :description, :payment_method, :vendor_name)""",
                    {
                        "category_id": category_lookup[category_name], "expense_date": expense_date,
                        "amount": Decimal(str(amount)), "description": description or None,
                        "payment_method": payment_method or None, "vendor_name": vendor_name or None,
                    },
                )
                st.success("Expense saved.")
                st.rerun()

    st.subheader(f"This month · {len(expenses)} transactions")
    if expenses.empty:
        st.info("No expense transactions have been recorded this month.")
        return
    st.dataframe(
        expenses.drop(columns=["category_id"]),
        use_container_width=True,
        hide_index=True,
        column_config={"amount": st.column_config.NumberColumn("Amount", format="$%.2f")},
    )
    labels = {
        int(row.expense_id): f"{row.expense_date} · {row.category_name} · {money(row.amount)} · {row.description or 'No description'}"
        for row in expenses.itertuples()
    }
    selected_id = st.selectbox("Select a transaction to edit or delete", list(labels), format_func=lambda key: labels[key])
    selected = expenses.loc[expenses["expense_id"] == selected_id].iloc[0]
    category_lookup = dict(zip(categories["category_name"], categories["category_id"]))
    selected_category = str(selected["category_name"])

    with st.expander("Edit selected expense"):
        with st.form("edit_expense"):
            a, b, c = st.columns(3)
            category_name = a.selectbox("Category", list(category_lookup), index=list(category_lookup).index(selected_category))
            expense_date = b.date_input("Date", value=pd.Timestamp(selected["expense_date"]).date(), min_value=current_start, max_value=next_start - timedelta(days=1))
            amount = c.number_input("Amount", min_value=0.0, step=1.0, value=float(selected["amount"]), format="%.2f")
            description = st.text_input("Description", value=selected["description"] or "")
            d, e = st.columns(2)
            payment_method = d.text_input("Payment method", value=selected["payment_method"] or "")
            vendor_name = e.text_input("Vendor", value=selected["vendor_name"] or "")
            save_edit = st.form_submit_button("Save updates", type="primary")
        if save_edit:
            if amount < 0:
                st.error("Amount cannot be negative.")
            else:
                run_write(
                    """UPDATE household.expenses SET category_id=:category_id, expense_date=:expense_date,
                       amount=:amount, description=:description, payment_method=:payment_method,
                       vendor_name=:vendor_name
                       WHERE expense_id=:expense_id AND expense_date >= :current_start AND expense_date < :next_start""",
                    {
                        "category_id": category_lookup[category_name], "expense_date": expense_date,
                        "amount": Decimal(str(amount)), "description": description or None,
                        "payment_method": payment_method or None, "vendor_name": vendor_name or None,
                        "expense_id": int(selected_id), "current_start": current_start, "next_start": next_start,
                    },
                )
                st.success("Expense updated.")
                st.rerun()

    with st.form("delete_expense"):
        confirm_delete = st.checkbox("I understand this permanently removes the selected current-month expense.")
        delete = st.form_submit_button("Delete selected expense", type="secondary", disabled=not confirm_delete)
    if delete:
        deleted = run_write(
            "DELETE FROM household.expenses WHERE expense_id=:expense_id AND expense_date >= :current_start AND expense_date < :next_start",
            {"expense_id": int(selected_id), "current_start": current_start, "next_start": next_start},
        )
        st.success(f"Deleted {deleted} expense record(s).")
        st.rerun()


def show_budgets(current_start: date, categories: pd.DataFrame) -> None:
    st.header("Monthly budgets")
    st.markdown("<p class='section-note'>Set a plan per category and month. Saving an existing category/month pair adjusts that budget.</p>", unsafe_allow_html=True)
    if categories.empty:
        st.warning("Create a category before setting a budget.")
        return
    category_lookup = dict(zip(categories["category_name"], categories["category_id"]))
    with st.form("save_budget"):
        a, b, c = st.columns(3)
        category_name = a.selectbox("Category", list(category_lookup), key="budget_category")
        budget_month = b.date_input("Budget month", value=current_start, help="Use the first day of the month.")
        budget_amount = c.number_input("Planned amount", min_value=0.0, step=25.0, format="%.2f")
        save_budget = st.form_submit_button("Save or adjust budget", type="primary")
    if save_budget:
        normalized_month = budget_month.replace(day=1)
        run_write(
            """INSERT INTO household.monthly_budgets (category_id, budget_month, budget_amount)
               VALUES (:category_id, :budget_month, :budget_amount)
               ON CONFLICT (budget_month, category_id)
               DO UPDATE SET budget_amount=EXCLUDED.budget_amount""",
            {"category_id": category_lookup[category_name], "budget_month": normalized_month, "budget_amount": Decimal(str(budget_amount))},
        )
        st.success("Budget saved.")
        st.rerun()

    budgets = read_frame(
        """SELECT b.budget_id, b.budget_month, c.category_name, b.category_id, b.budget_amount
           FROM household.monthly_budgets AS b
           JOIN household.expense_categories AS c ON c.category_id=b.category_id
           ORDER BY b.budget_month DESC, c.category_name"""
    )
    st.subheader("Budget plan")
    st.dataframe(
        budgets.drop(columns=["category_id"]) if not budgets.empty else budgets,
        use_container_width=True,
        hide_index=True,
        column_config={"budget_amount": st.column_config.NumberColumn("Budget", format="$%.2f")},
    )
    if budgets.empty:
        return
    labels = {
        int(row.budget_id): f"{row.budget_month} · {row.category_name} · {money(row.budget_amount)}"
        for row in budgets.itertuples()
    }
    chosen_id = st.selectbox("Select a budget to remove", list(labels), format_func=lambda key: labels[key])
    with st.form("delete_budget"):
        confirm = st.checkbox("I understand this removes the selected budget plan.")
        delete_budget = st.form_submit_button("Delete selected budget", disabled=not confirm)
    if delete_budget:
        deleted = run_write("DELETE FROM household.monthly_budgets WHERE budget_id=:budget_id", {"budget_id": int(chosen_id)})
        st.success(f"Deleted {deleted} budget row(s).")
        st.rerun()


def show_categories(categories: pd.DataFrame) -> None:
    st.header("Expense categories")
    st.markdown("<p class='section-note'>Keep category names clear and reusable. Category deletion is blocked by the database if expenses or budgets still reference it.</p>", unsafe_allow_html=True)
    st.dataframe(categories, use_container_width=True, hide_index=True)

    with st.expander("＋ Add a category"):
        with st.form("add_category", clear_on_submit=True):
            name = st.text_input("Category name", max_chars=100)
            description = st.text_area("Description", max_chars=1000)
            add = st.form_submit_button("Add category", type="primary")
        if add:
            if not name.strip():
                st.error("Enter a category name.")
            else:
                run_write(
                    "INSERT INTO household.expense_categories (category_name, description) VALUES (:name, :description)",
                    {"name": name.strip(), "description": description.strip() or None},
                )
                st.success("Category added.")
                st.rerun()

    if categories.empty:
        return
    labels = {
        int(row.category_id): f"{row.category_name} · {row.description or 'No description'}"
        for row in categories.itertuples()
    }
    chosen_id = st.selectbox("Choose a category to edit or delete", list(labels), format_func=lambda key: labels[key])
    chosen = categories.loc[categories["category_id"] == chosen_id].iloc[0]
    with st.expander("Edit selected category"):
        with st.form("edit_category"):
            name = st.text_input("Category name", value=str(chosen["category_name"]), max_chars=100)
            description = st.text_area("Description", value=chosen["description"] or "", max_chars=1000)
            save = st.form_submit_button("Save category")
        if save:
            if not name.strip():
                st.error("Enter a category name.")
            else:
                run_write(
                    "UPDATE household.expense_categories SET category_name=:name, description=:description WHERE category_id=:category_id",
                    {"name": name.strip(), "description": description.strip() or None, "category_id": int(chosen_id)},
                )
                st.success("Category updated.")
                st.rerun()
    with st.form("delete_category"):
        confirm = st.checkbox("I understand this removes only the category row; related records are not deleted.")
        delete_category = st.form_submit_button("Delete selected category", disabled=not confirm)
    if delete_category:
        try:
            deleted = run_write(
                "DELETE FROM household.expense_categories WHERE category_id=:category_id",
                {"category_id": int(chosen_id)},
            )
            st.success(f"Deleted {deleted} category row(s).")
            st.rerun()
        except Exception as exc:
            st.error(f"Could not delete this category. It may still be referenced by expenses or budgets. Details: {exc}")


def show_comparison(current_start: date, next_start: date, previous_start: date) -> None:
    st.header("Month-over-month comparison")
    current_name = pd.Timestamp(current_start).strftime("%B %Y")
    previous_name = pd.Timestamp(previous_start).strftime("%B %Y")
    st.markdown(f"<p class='section-note'>Compare {current_name} with {previous_name}, by category.</p>", unsafe_allow_html=True)
    comparison = load_comparison(current_start, next_start, previous_start)
    if comparison.empty:
        st.info("No categories are available yet.")
        return
    current_total = total(comparison, "current_spend")
    previous_total = total(comparison, "previous_spend")
    change = current_total - previous_total
    metrics = st.columns(3)
    metrics[0].metric(f"Spent · {current_name}", money(current_total))
    metrics[1].metric(f"Spent · {previous_name}", money(previous_total))
    metrics[2].metric("Change", money(change), "Higher" if change > 0 else "Lower" if change < 0 else "No change", delta_color="inverse")

    chart = comparison.set_index("category_name")[["previous_spend", "current_spend"]].copy()
    chart.columns = [previous_name, current_name]
    st.bar_chart(chart, color=["#9eb7c5", "#178477"], height=360)
    display = comparison[[
        "category_name", "previous_spend", "current_spend", "change", "change_percent",
        "budget_amount", "remaining_budget", "status",
    ]].copy()
    display.columns = ["Category", f"{previous_name} spend", f"{current_name} spend", "Change", "Change %", "Budget", "Budget remaining", "Status"]
    st.dataframe(
        display,
        use_container_width=True,
        hide_index=True,
        column_config={
            f"{previous_name} spend": st.column_config.NumberColumn(format="$%.2f"),
            f"{current_name} spend": st.column_config.NumberColumn(format="$%.2f"),
            "Change": st.column_config.NumberColumn(format="$%.2f"),
            "Change %": st.column_config.NumberColumn(format="%.1f%%"),
            "Budget": st.column_config.NumberColumn(format="$%.2f"),
            "Budget remaining": st.column_config.NumberColumn(format="$%.2f"),
        },
    )
    render_suggestions(comparison)


def target_from_clarification(answer: str) -> str | None:
    table, ambiguous = resolve_target_table(answer, operation=None, read_only=False)
    return None if ambiguous else table


def show_llm_chat() -> None:
    st.header("Ask in plain English")
    st.markdown(
        "<p class='section-note'>Ask to add, update, delete, or look up household expenses, categories, and budgets. "
        "The app previews every database change and waits for your confirmation.</p>",
        unsafe_allow_html=True,
    )
    if not st.session_state.get("expense_chat_messages"):
        st.session_state["expense_chat_messages"] = [
            {
                "role": "assistant",
                "content": "Try: ‘Show my current month expenses against budget’ or ‘Add a $42.50 dinner expense at a restaurant.’",
            }
        ]

    for message in st.session_state["expense_chat_messages"]:
        with st.chat_message(message["role"]):
            st.write(message["content"])
            if message.get("sql"):
                with st.expander("View SQL"):
                    st.code(message["sql"], language="sql")
            if isinstance(message.get("data"), pd.DataFrame):
                result = message["data"]
                st.caption(f"{len(result)} row(s) returned")
                st.dataframe(result, use_container_width=True, hide_index=True)

    pending = st.session_state.get("pending_expense_chat_write")
    if pending:
        with st.container(border=True):
            st.subheader("Review this change")
            st.write(pending["summary"])
            st.code(pending["sql"], language="sql")
            confirm_col, cancel_col, _ = st.columns([1, 1, 4])
            if confirm_col.button("Confirm and apply", type="primary", key="confirm_chat_write"):
                try:
                    result_message = execute_expense_change(
                        validate_expense_change(
                            pending["sql"],
                            expected_operation=pending["operation"],
                            expected_table=pending["target_table"],
                        )
                    )
                    st.session_state["expense_chat_messages"].append(
                        {
                            "role": "assistant",
                            "content": f"{pending['summary']} {result_message}",
                        }
                    )
                    st.session_state.pop("pending_expense_chat_write", None)
                    st.rerun()
                except Exception as exc:
                    st.error(f"Could not apply the change: {exc}")
            if cancel_col.button("Cancel", key="cancel_chat_write"):
                st.session_state["expense_chat_messages"].append(
                    {"role": "assistant", "content": "Cancelled. No database change was made."}
                )
                st.session_state.pop("pending_expense_chat_write", None)
                st.rerun()

    user_text = None if pending else st.chat_input("What would you like to add, change, delete, or look up?")
    if not user_text:
        return
    st.session_state["expense_chat_messages"].append({"role": "user", "content": user_text})

    original = user_text
    forced_target: str | None = None
    waiting_for = st.session_state.pop("expense_chat_waiting_for_table", None)
    if waiting_for:
        forced_target = target_from_clarification(user_text)
        if forced_target is None:
            st.session_state["expense_chat_waiting_for_table"] = waiting_for
            st.session_state["expense_chat_messages"].append(
                {"role": "assistant", "content": "Please choose one table: expenses, expense categories, or monthly budgets."}
            )
            st.rerun()
        original = waiting_for["request"]

    read_only = is_read_request(original)
    operation = requested_operation(original)
    if forced_target is None:
        target_table, ambiguous = resolve_target_table(original, operation, read_only)
        if ambiguous or target_table is None:
            st.session_state["expense_chat_waiting_for_table"] = {"request": original}
            st.session_state["expense_chat_messages"].append(
                {
                    "role": "assistant",
                    "content": "Which table should this affect: expenses, expense categories, or monthly budgets?",
                }
            )
            st.rerun()
    else:
        target_table = forced_target

    try:
        client = OpenAI()
        generation_request = original
        if forced_target:
            generation_request += f"\nThe user clarified that the target table is {TABLE_NAMES[forced_target]}."
        generated = generate_chat_sql(
            client,
            generation_request,
            operation,
            read_only,
            target_table,
            st.session_state["expense_chat_messages"],
        )
        expected_table = TABLE_NAMES[target_table]
        if generated.target_table != expected_table:
            raise ValueError(f"The model selected {generated.target_table}; expected {expected_table}.")
        expected_operation = "SELECT" if read_only else operation
        if expected_operation and generated.operation != expected_operation:
            raise ValueError(f"This request requires {expected_operation}; model returned {generated.operation}.")

        if read_only:
            sql = validate_expense_select(generated.sql, expected_table=expected_table)
            result = execute_expense_select_frame(sql)
            st.session_state["expense_chat_messages"].append(
                {
                    "role": "assistant",
                    "content": f"{generated.summary} The database returned {len(result)} row(s).",
                    "sql": sql,
                    "data": result,
                }
            )
        else:
            sql = validate_expense_change(
                generated.sql,
                expected_operation=operation,
                expected_table=expected_table,
            )
            st.session_state["pending_expense_chat_write"] = {
                "operation": generated.operation,
                "target_table": generated.target_table,
                "sql": sql,
                "summary": generated.summary,
            }
            st.session_state["expense_chat_messages"].append(
                {"role": "assistant", "content": "I prepared this change for review. Confirm it below to apply it."}
            )
    except Exception as exc:
        st.session_state["expense_chat_messages"].append(
            {"role": "assistant", "content": f"I could not prepare that request: {exc}"}
        )
    st.rerun()


try:
    current_start, next_start, previous_start = month_bounds()
    categories = load_categories()
except Exception as exc:
    st.error(f"Could not connect to the household expense database: {exc}")
    st.info("Check DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASSWORD and confirm the household tables exist.")
    st.stop()

st.sidebar.markdown("# 💸 Household Spend")
st.sidebar.caption("A practical view of your month, budgets, and spending patterns.")
st.sidebar.markdown("---")
st.sidebar.caption(f"Current month · {pd.Timestamp(current_start).strftime('%B %Y')}")
st.sidebar.caption(f"{len(categories)} active expense categories")

overview_tab, manage_tab, trends_tab, chat_tab = st.tabs(
    ["Overview", "Manage", "Compare months", "Ask in plain English"]
)
with overview_tab:
    try:
        show_overview(current_start, next_start, previous_start)
    except Exception as exc:
        st.error(f"Could not load the overview: {exc}")
with manage_tab:
    expense_tab, budget_tab, category_tab = st.tabs(["Expenses", "Budgets", "Categories"])
    with expense_tab:
        try:
            show_expenses(current_start, next_start, categories)
        except Exception as exc:
            st.error(f"Could not load or save expenses: {exc}")
    with budget_tab:
        try:
            show_budgets(current_start, categories)
        except Exception as exc:
            st.error(f"Could not load or save budgets: {exc}")
    with category_tab:
        try:
            show_categories(categories)
        except Exception as exc:
            st.error(f"Could not load or save categories: {exc}")
with trends_tab:
    try:
        show_comparison(current_start, next_start, previous_start)
    except Exception as exc:
        st.error(f"Could not compare monthly spending: {exc}")
with chat_tab:
    show_llm_chat()
