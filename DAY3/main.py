from huggingface_hub import InferenceClient
from dotenv import load_dotenv
import os

load_dotenv()
token = os.getenv("HF_TOKEN")
if not token or not token.startswith("hf_"):
    raise ValueError(
        "HF_TOKEN must be a Hugging Face user access token starting with 'hf_'. "
        "Create one with Inference Providers permission and set it in DAY3/.env."
    )

client = InferenceClient(token=token)

response = client.chat_completion(
    model = 'meta-llama/Llama-3.3-70B-Instruct',
    messages= [
        {"role": "user", "content": "tell me about Spark"}
    ],
    max_tokens=20
)

print(response.choices[0].message.content)
