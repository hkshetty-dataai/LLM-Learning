from openai import OpenAI
import json
from dotenv import load_dotenv
from tools import get_schema, execute_query, get_list_tables

load_dotenv()

# Read API key from .env
client = OpenAI()

# Get table schema
schema = get_schema("orders")

my_tools = [
    {
        "type":"function",
        "name":"execute_query",
        "description":"Use this tool to execute sql on postgres DB.",
        "parameters": {
            "type":"object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "sql query that has to be executed."
                }
            },
            "required": ["query"]
        }
    },
    {
            "type":"function",
            "name":"get_schema",
            "description":" use this tool to get schema of table",
            "parameters": {
                "type":"object",
                "properties": {
                    "table_name": {
                        "type": "string",
                        "description": "table name for which schema is required."
                    }
                },
                "required": ["table_name"]
            }
        },
        {
            "type":"function",
            "name":"get_list_tables",
            "description":" use this tool to get all the available table list from database",
        }
]


response = client.responses.create(model = 'gpt-5.6-sol',
                                   input = "give me top 5 products by sales",
                                #    input = "Tell me about spark in 10 words",
                                   tools = my_tools)

reponse_id = response.id

tool_mapping = {'execute_query': execute_query, 'get_schema': get_schema, "get_list_tables": get_list_tables }
while True:
    tool_outputs = []
    llm_output = response.output
    for item in llm_output:
        if item.type == 'function_call':
            args = json.loads(item.arguments)
            function_name = item.name
            print(function_name, args)
            call_function = tool_mapping[function_name]
            tool_result = call_function(**args)
            call_id = item.call_id
            tool_outputs.append({"type": "function_call_output",
               "call_id": call_id,
               "output": str(tool_result)}
            )
    if not tool_outputs:
        print(tool_outputs)
        break

    response = client.responses.create(model = 'gpt-5.6-sol',
                                   input = tool_outputs,
                                   previous_response_id=reponse_id,
                                   tools = my_tools)
    reponse_id = response.id

print(response.output_text)