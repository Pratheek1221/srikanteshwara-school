from fastapi import FastAPI, APIRouter, HTTPException
from dotenv import load_dotenv
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
import os
import logging
from pathlib import Path
from pydantic import BaseModel, Field, ConfigDict
from typing import List, Optional
import uuid
import asyncio
from google import genai
from datetime import datetime, timezone


ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

# MongoDB connection
mongo_url = os.environ['MONGO_URL']
client = AsyncIOMotorClient(mongo_url)
db = client[os.environ['DB_NAME']]

# Create the main app without a prefix
app = FastAPI()

# Create a router with the /api prefix
api_router = APIRouter(prefix="/api")


# Define Models
class StatusCheck(BaseModel):
    model_config = ConfigDict(extra="ignore")  # Ignore MongoDB's _id field
    
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    client_name: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class StatusCheckCreate(BaseModel):
    client_name: str

class Enquiry(BaseModel):
    name: str
    email: str
    grade: str
    message: Optional[str] = ""

class ChatRequest(BaseModel):
    message: str

# Add your routes to the router instead of directly to app
@api_router.get("/")
async def root():
    return {"message": "Srikanteshwara School API", "status": "ok"}

@api_router.get("/content")
async def get_content():
    return {"notices": [], "events": [], "message": "Official content will appear here once provided by the school."}

@api_router.post("/enquiries")
async def create_enquiry(input: Enquiry):
    doc = input.model_dump()
    doc["created_at"] = datetime.now(timezone.utc).isoformat()
    doc["id"] = str(uuid.uuid4())
    await db.enquiries.insert_one(doc)
    return {"id": doc["id"], "message": "Enquiry received"}

@api_router.post("/chat")
async def chat(input: ChatRequest):
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise HTTPException(status_code=503, detail="Chat assistant is not configured")
    try:
        client = genai.Client(api_key=api_key)
        prompt = ("You are the friendly official assistant for Srikanteshwara School, serving LKG to Grade 10. "
                  "Use only the placeholder context below, never invent official facts, and clearly say when information is pending. "
                  "Keep answers concise and helpful. Placeholder context: address, phone, email, principal, fees, dates, staff, "
                  "facilities and admissions details are not yet provided. User question: " + input.message)
        response = await asyncio.wait_for(
            client.aio.models.generate_content(model="gemini-3.8-flash", contents=prompt),
            timeout=15,
        )
        reply = response.text or "I’m sorry, I could not answer that right now."
        await db.chat_messages.insert_one({"role": "user", "message": input.message, "reply": reply, "created_at": datetime.now(timezone.utc).isoformat()})
        return {"reply": reply}
    except Exception as exc:
        logger.exception("Gemini request failed: %s", exc)
        raise HTTPException(status_code=502, detail="The school assistant is temporarily unavailable")

@api_router.post("/status", response_model=StatusCheck)
async def create_status_check(input: StatusCheckCreate):
    status_dict = input.model_dump()
    status_obj = StatusCheck(**status_dict)
    
    # Convert to dict and serialize datetime to ISO string for MongoDB
    doc = status_obj.model_dump()
    doc['timestamp'] = doc['timestamp'].isoformat()
    
    _ = await db.status_checks.insert_one(doc)
    return status_obj

@api_router.get("/status", response_model=List[StatusCheck])
async def get_status_checks():
    # Exclude MongoDB's _id field from the query results
    status_checks = await db.status_checks.find({}, {"_id": 0}).to_list(1000)
    
    # Convert ISO string timestamps back to datetime objects
    for check in status_checks:
        if isinstance(check['timestamp'], str):
            check['timestamp'] = datetime.fromisoformat(check['timestamp'])
    
    return status_checks

# Include the router in the main app
app.include_router(api_router)

app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=os.environ.get('CORS_ORIGINS', '*').split(','),
    allow_methods=["*"],
    allow_headers=["*"],
)

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

@app.on_event("shutdown")
async def shutdown_db_client():
    client.close()