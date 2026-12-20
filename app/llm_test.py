import os
from dotenv import load_dotenv
from google import genai

# connection between python and llm gemini 
load_dotenv() # connection between .env and the application
client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
resp = client.models.generate_content(
    model=os.environ.get("GEMINI_MODEL", "gemini-3.8-flash"),
    contents="Give 3 Arabic and English job title variants for Senior Accountant.",
)
print(resp.text)