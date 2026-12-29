from fastapi import FastAPI
from datetime import datetime

app = FastAPI(
    title="LIVE ALERTS STOCK:CUPID",
    description="API for live stock alerts: CUPID",
    version="1.0.0"
)

# Endpoint 1: Health Check
@app.get('/')
def home():
    return {
        "message": "FastAPI Application is running",
        "status": "healthy"
    }

@app.get('/users/{user_id}')
def get_admin(user_id: int):
    return {
        "user_id": user_id,
        "name": "Yashasvi",
        "role": "Software Developer",
        "timestamp": datetime.now().isoformat()
    }
