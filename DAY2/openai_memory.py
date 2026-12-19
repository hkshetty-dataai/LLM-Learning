from openai import OpenAI
from dotenv import load_dotenv

load_dotenv()

client = OpenAI()

chat_history = []

while True:
    user_input = input("ask your question: ")

    if user_input.lower() in ["exit", "quit", "bye"]:
        break
    
    chat_history.append({
        "role": "user",
        "content": user_input
    })
    response = client.responses.create(model='gpt-5.6-sol',
                                       input=chat_history)
    assistant_response = response.output_text

    chat_history.append({
        "role": "assistant",
        "content": assistant_response
    })

    print("Assistant:", assistant_response)
