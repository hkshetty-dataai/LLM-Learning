from openai import OpenAI
from dotenv import load_dotenv

load_dotenv()

client = OpenAI()


response = client.responses.create(model = 'gpt-5.6-sol',
                                   input = "Whats the temprature in Austin today",
                                   tools = [{"type": "web_search"}])

print(response.output_text)
