from openai import OpenAI
from dotenv import load_dotenv
from pydantic import BaseModel, Field
from typing import Literal, Optional

load_dotenv()

client = OpenAI()

class SQLOutput(BaseModel):
    sql : str
    explanation : str = Field(description='this should have explanation of the answer generated')
    operation_type : Literal["INSERT","DELETE","SELECT","UPDATE"]
    tables_used : list[str]
    filter_user : Optional[list[str]]
    clarity : int = Field("rate the user question on the clarity", ge=1, le=10)

previous_response_id: str | None = None
history = []
history.append({"role":"system",""
"content":"You are an expert data engineer, Explain concept with simple example"})

while True:
    user_input = input("Ask your question :")
    if user_input.lower() == 'exit':
        break

    if not user_input.strip():
        continue

    history.append({"role":"user","content":user_input})

    request = {
        "model": "gpt-5.6",
        "input": history,
        "text_format" : SQLOutput,
    }
    if previous_response_id is not None:
        request["previous_response_id"] = previous_response_id

    response = client.responses.parse(**request)
    previous_response_id = response.id
    result = response.output_parsed

    print(result.sql)
    print(result.explanation)
    print(result.operation_type)
    print(result.tables_used)
    print(result.filter_user)
    print(result.clarity)
    # print(response.id)

# while True:
#     user_input = input("Ask your question :")
#     if user_input.lower() == 'exit':
#         break

#     if not user_input.strip():
#         continue

#     request = {
#         "model": "gpt-5.6",
#         "input": user_input,
#     }
#     if previous_response_id is not None:
#         request["previous_response_id"] = previous_response_id

#     response = client.responses.create(**request)
#     previous_response_id = response.id
#     print(response.output_text)
#     print(response.id)
    
