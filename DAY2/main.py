from openai import OpenAI
from dotenv import load_dotenv
import os
import re
from mydb import get_schema, execute_query

load_dotenv()

# Read API key from .env
client = OpenAI()

# Get table schema
schema = get_schema("my_first_ai")

print(schema)

user_input = input("Ask your question: ")

final_prompt = f"""
You are a PostgreSQL SQL query generator.

Use ONLY the schema provided below.
Generate a valid PostgreSQL SELECT query.

Rules:
- Return SQL only.
- Do not include explanations.
- Do not include Markdown code fences.
- Use only existing table and column names.
- Use the schema name my_first_ai when referencing tables.
- Do not generate INSERT, UPDATE, DELETE, DROP, or ALTER statements.

Schema:
{schema}

Question:
{user_input}
"""

response = client.responses.create(
    model="gpt-5.6",
    input=final_prompt
)

# Extract generated SQL
query = response.output_text.strip()

# Remove Markdown code fences if the model includes them
query = re.sub(r"^```(?:sql)?\s*|\s*```$", "", query, flags=re.IGNORECASE).strip()

print("\nGenerated SQL:")
print(query)

# Basic safety validation: allow SELECT only
if not re.match(r"^\s*(SELECT|WITH)\b", query, flags=re.IGNORECASE):
    raise ValueError("Only SELECT queries are allowed.")

# Execute query
result = execute_query(query)

print("\nQuery Result:")
print(result)
