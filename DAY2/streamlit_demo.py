import streamlit as st
from openai import OpenAI
from dotenv import load_dotenv


load_dotenv()

# Read API key from .env
client = OpenAI()


st.title("DataGPT")

st.write("Wlecome to data assistance")

user_input = st.text_input("Ask Your question")

if st.button("Submit"):
    response = client.responses.create(
    model="gpt-5.6",
    input=user_input)
   
    result = response.output_text.strip()
    st.write(result)