"""Read-only, domain-aware SQL reporting app with optional email delivery."""
import os
import re
import smtplib
from email.message import EmailMessage

import pandas as pd
import streamlit as st
from dotenv import load_dotenv
from openai import OpenAI

from DAY2.mydb import execute_query, get_schema, list_domains, list_tables


load_dotenv()
st.set_page_config(page_title="DataGPT | Data reports", page_icon="📊", layout="wide")

st.title("📊 DataGPT")
st.caption("Ask a question about a data domain and receive a read-only report.")

with st.expander("How these enhancements work", expanded=True):
    st.markdown(
        """
1. **Read-only access:** generated SQL must be a single `SELECT` query. The database connection also executes it in a read-only transaction, so write operations are rejected by PostgreSQL.
2. **Choose a data domain:** select a database schema/domain before asking your question. The app supplies only that schema's available tables and columns to the SQL generator.
3. **23 tables per schema:** the app shows the table count and names for each selected schema. It reports whether the schema has 23 tables; it does not create or alter your database structure.
4. **Email report:** after generating a report, enter a recipient and send the results as a CSV attachment. Configure SMTP settings in environment variables first.
        """
    )

try:
    domains = list_domains()
except Exception as exc:
    st.error(f"Could not load database schemas: {exc}")
    st.stop()

if not domains:
    st.warning("No accessible schemas were found in this database.")
    st.stop()

domain = st.selectbox("Which domain data would you like to analyze?", domains)
tables = list_tables(domain)
st.caption(f"Domain `{domain}` contains **{len(tables)} tables** (assignment target: 23).")
if len(tables) < 10:
    st.warning(f"This schema currently has {len(tables)} tables. The database must be provisioned with 23 tables to meet the assignment target.")
with st.expander(f"Tables in {domain}"):
    st.write(", ".join(tables) if tables else "No tables found.")

with st.container(border=True):
    question = st.text_input(
        "What would you like to know?",
        placeholder="For example: Show monthly order totals by status",
    )
    run_report = st.button("Generate report", type="primary", disabled=not question.strip())


def generate_sql(user_question: str, schema_name: str, schema: str) -> str:
    prompt = f"""
You generate PostgreSQL read-only queries. Generate exactly one SELECT query.
Use only tables and columns in the schema below. Fully qualify table names with
the selected schema {schema_name!r}. Do not include markdown or explanations.
Never use INSERT, UPDATE, DELETE, MERGE, CREATE, DROP, ALTER, TRUNCATE, COPY,
GRANT, REVOKE, CALL, or multiple statements.

Available schema:
{schema}

Question: {user_question}
"""
    response = OpenAI().responses.create(model="gpt-5.6", input=prompt)
    return re.sub(r"^```(?:sql)?\s*|\s*```$", "", response.output_text.strip(), flags=re.I).strip()


def render_report(data: pd.DataFrame, sql: str) -> None:
    st.success(f"Report ready · {len(data):,} rows")
    if data.empty:
        st.info("The query ran successfully but returned no rows.")
    else:
        numeric = list(data.select_dtypes(include="number").columns)
        st.metric("Rows returned", f"{len(data):,}")
        if numeric:
            st.subheader("Visual summary")
            categories = [c for c in data if c not in numeric and 1 < data[c].nunique(dropna=True) <= 30]
            if categories:
                grouped = data.groupby(categories[0], dropna=False)[numeric[0]].sum().sort_values(ascending=False).head(20)
                st.bar_chart(grouped, use_container_width=True)
                st.caption(f"{numeric[0]} by {categories[0]}")
            else:
                st.bar_chart(data[numeric[:3]], use_container_width=True)
        st.subheader("Result details")
        st.dataframe(data, use_container_width=True, hide_index=True)
    with st.expander("View generated SQL"):
        st.code(sql, language="sql")
    st.download_button("Download results as CSV", data=data.to_csv(index=False).encode("utf-8"),
                       file_name="datagpt_report.csv", mime="text/csv")
    st.session_state["last_report"] = {"data": data, "sql": sql, "domain": domain}


def send_email_report(recipient: str, report: dict) -> None:
    required = ["SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "REPORT_FROM_EMAIL"]
    missing = [name for name in required if not os.getenv(name)]
    if missing:
        raise RuntimeError("Email is not configured. Set: " + ", ".join(missing))
    message = EmailMessage()
    message["Subject"] = f"DataGPT report: {report['domain']}"
    message["From"] = os.environ["REPORT_FROM_EMAIL"]
    message["To"] = recipient
    message.set_content(f"Your {report['domain']} report is attached as a CSV.\n\nQuery:\n{report['sql']}")
    csv = report["data"].to_csv(index=False).encode("utf-8")
    message.add_attachment(csv, maintype="text", subtype="csv", filename="datagpt_report.csv")
    with smtplib.SMTP(os.environ["SMTP_HOST"], int(os.environ["SMTP_PORT"]), timeout=20) as server:
        server.starttls()
        server.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
        server.send_message(message)


if run_report:
    try:
        with st.spinner("Building your report..."):
            metadata = get_schema(domain)
            schema_text = metadata.to_string(index=False)
            sql = generate_sql(question.strip(), domain, schema_text)
            result = execute_query(sql)
        render_report(result, sql)
    except Exception as exc:
        st.error(f"Could not generate the report: {exc}")

report = st.session_state.get("last_report")
if report:
    st.subheader("Email this report")
    st.caption("Requires SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, and REPORT_FROM_EMAIL in the app environment.")
    with st.form("email_report_form"):
        recipient = st.text_input("Recipient email address")
        send_email = st.form_submit_button("Send report", disabled=not recipient.strip())
    if send_email:
        try:
            send_email_report(recipient.strip(), report)
            st.success(f"Report sent to {recipient.strip()}.")
        except Exception as exc:
            st.error(f"Could not send the email: {exc}")
