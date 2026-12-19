"""Small CLI chat for household expense SQL tools."""
import json

from dotenv import load_dotenv
from openai import OpenAI

from expense_db_tools import (
    execute_expense_change,
    execute_expense_select,
    get_expense_categories,
    get_expense_schema,
    validate_expense_change,
)


load_dotenv()
client = OpenAI()
MODEL = "gpt-5.6-sol"

INSTRUCTIONS = """
You are a small household-expense database assistant. Use the provided tools to
answer questions about the household schema. Use SELECT for lookups and reports.
For INSERT, UPDATE, or DELETE requests, first get the schema and real category
IDs/names when needed, then prepare one simple statement targeting exactly one
of household.expenses, household.expense_categories, or
household.monthly_budgets. Never use guessed IDs. Do not modify a second table
as a side effect. If the user has not made the target table clear, ask a short
follow-up question before calling a write tool. The write tool will show the SQL
and ask the user to confirm before it executes. Do not claim a write succeeded
until the tool reports success.
"""

TOOLS = [
    {
        "type": "function",
        "name": "get_expense_schema",
        "description": "Get the columns for household.expenses, household.expense_categories, and household.monthly_budgets.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
    {
        "type": "function",
        "name": "get_expense_categories",
        "description": "Get real category IDs and names. Call this before inserting or changing an expense category reference.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
    {
        "type": "function",
        "name": "execute_expense_select",
        "description": "Run one read-only SELECT against the household expense tables.",
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "One SELECT statement."}},
            "required": ["query"],
        },
    },
    {
        "type": "function",
        "name": "execute_expense_change",
        "description": "Prepare one INSERT, UPDATE, or DELETE on one household expense table. The CLI will show the SQL and ask for confirmation before execution.",
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "One INSERT, UPDATE, or DELETE statement."}},
            "required": ["query"],
        },
    },
]


def run_tool(name: str, arguments: dict[str, str]) -> str:
    if name == "get_expense_schema":
        return get_expense_schema()
    if name == "get_expense_categories":
        return get_expense_categories()
    if name == "execute_expense_select":
        return execute_expense_select(arguments["query"])
    if name == "execute_expense_change":
        query = validate_expense_change(arguments["query"])
        print("\nProposed SQL:\n" + query)
        confirmation = input("Apply this change? Type YES to commit: ").strip()
        if confirmation.upper() != "YES":
            return "Cancelled by the user. No database change was made."
        return execute_expense_change(query)
    raise ValueError(f"Unknown tool: {name}")


def handle_tool_calls(response):
    """Run requested tools and continue until the model returns a final answer."""
    current = response
    for _ in range(6):
        calls = [item for item in current.output if item.type == "function_call"]
        if not calls:
            return current

        outputs = []
        for call in calls:
            try:
                arguments = json.loads(call.arguments)
                result = run_tool(call.name, arguments)
            except Exception as exc:
                result = f"Tool error: {exc}"
            outputs.append(
                {
                    "type": "function_call_output",
                    "call_id": call.call_id,
                    "output": str(result),
                }
            )

        current = client.responses.create(
            model=MODEL,
            instructions=INSTRUCTIONS,
            input=outputs,
            previous_response_id=current.id,
            tools=TOOLS,
        )
    raise RuntimeError("The assistant reached the tool-call limit for this request.")


def main() -> None:
    print("Household expense assistant. Type 'exit' to quit.")
    previous_response_id: str | None = None

    while True:
        question = input("\nAsk about expenses, categories, or budgets: ").strip()
        if question.lower() in {"exit", "quit", "bye"}:
            break
        if not question:
            continue

        try:
            response = client.responses.create(
                model=MODEL,
                instructions=INSTRUCTIONS,
                input=question,
                previous_response_id=previous_response_id,
                tools=TOOLS,
            )
            response = handle_tool_calls(response)
            previous_response_id = response.id
            print("\nAssistant: " + response.output_text)
        except Exception as exc:
            print(f"Could not process that request: {exc}")


if __name__ == "__main__":
    main()
