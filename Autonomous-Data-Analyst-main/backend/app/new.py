import os
import uuid
import logging
import json
from typing import Dict, Any, List, Literal, Optional
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import psycopg2
from psycopg2.extras import RealDictCursor
from psycopg2 import OperationalError, DatabaseError
from fastapi import FastAPI, Request, UploadFile, File, Form, HTTPException, Query
from fastapi.responses import RedirectResponse, FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from passlib.context import CryptContext
from passlib.exc import UnknownHashError
from contextlib import contextmanager
from io import BytesIO
from pydantic import BaseModel
from urllib.parse import urlparse

# ============================================================
# LOGGING
# ============================================================
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("AI-DATA-ANALYST")

# ============================================================
# PATHS
# ============================================================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = BASE_DIR
FRONTEND_DIR = os.path.join(PROJECT_ROOT, "frontend")
UPLOAD_DIR = os.path.join(PROJECT_ROOT, "uploads")
CHART_DIR = os.path.join(PROJECT_ROOT, "charts")

os.makedirs(UPLOAD_DIR, exist_ok=True)
os.makedirs(CHART_DIR, exist_ok=True)

# ============================================================
# PASSWORD HASHING
# ============================================================
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

def hash_password(password: str):
    return pwd_context.hash(password)

def verify_password(password: str, hashed: str):
    try:
        return pwd_context.verify(password, hashed)
    except Exception:
        return False

# ============================================================
# DATABASE
# ============================================================
DATABASE_URL = os.environ.get("DATABASE_URL")

def get_connection():
    if not DATABASE_URL:
        raise Exception("DATABASE_URL not set")

    url = urlparse(DATABASE_URL)

    return psycopg2.connect(
        host=url.hostname,
        database=url.path[1:],
        user=url.username,
        password=url.password,
        port=url.port,
        sslmode="require"
    )

@contextmanager
def get_db():
    conn = None
    try:
        conn = get_connection()
        yield conn
    except OperationalError:
        raise HTTPException(503, "DB unavailable")
    except DatabaseError:
        raise HTTPException(500, "DB error")
    finally:
        if conn:
            conn.close()

# ============================================================
# CREATE TABLES (FIXED)
# ============================================================
def create_tables():
    with get_db() as conn:
        cur = conn.cursor()

        # USERS
        cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id SERIAL PRIMARY KEY,
            username VARCHAR(50) UNIQUE,
            email VARCHAR(100) UNIQUE,
            password_hash TEXT,
            created_at TIMESTAMP DEFAULT NOW(),
            is_admin BOOLEAN DEFAULT FALSE
        )
        """)

        # DATASETS
        cur.execute("""
        CREATE TABLE IF NOT EXISTS datasets (
            dataset_id SERIAL PRIMARY KEY,
            user_id INT,
            dataset_name TEXT,
            uploaded_at TIMESTAMP,
            is_processed BOOLEAN,
            row_count INT,
            column_types TEXT,
            file_size_bytes INT,
            tags TEXT,
            parent_dataset_id INT,
            transformation_summary TEXT
        )
        """)

        # RECIPES
        cur.execute("""
        CREATE TABLE IF NOT EXISTS recipes (
            recipe_id SERIAL PRIMARY KEY,
            user_id INT,
            name TEXT,
            description TEXT,
            steps_json TEXT,
            created_at TIMESTAMP DEFAULT NOW()
        )
        """)

        # DASHBOARDS
        cur.execute("""
        CREATE TABLE IF NOT EXISTS dashboards (
            dashboard_id SERIAL PRIMARY KEY,
            user_id INT,
            name TEXT,
            description TEXT,
            config_json TEXT,
            created_at TIMESTAMP DEFAULT NOW(),
            updated_at TIMESTAMP DEFAULT NOW()
        )
        """)

        conn.commit()

# ============================================================
# INIT ADMIN (FIXED)
# ============================================================
def init_admin():
    with get_db() as conn:
        cur = conn.cursor()

        cur.execute("SELECT user_id FROM users WHERE username='admin'")
        if cur.fetchone():
            return

        cur.execute("""
        INSERT INTO users (username, email, password_hash, is_admin)
        VALUES (%s, %s, %s, TRUE)
        """, (
            "admin",
            "admin@example.com",
            hash_password("admin123")
        ))

        conn.commit()
        logger.info("Admin created")

# ============================================================
# INIT DB ON START
# ============================================================
create_tables()
init_admin()

# ============================================================
# FASTAPI APP
# ============================================================
app = FastAPI()

app.add_middleware(
    SessionMiddleware,
    secret_key=os.environ.get("SESSION_SECRET", "secret")
)

# ============================================================
# AUTH HELPERS
# ============================================================
def get_current_user(request: Request):
    user = request.session.get("user")
    if not user:
        raise HTTPException(401, "Not logged in")
    return user

# ============================================================
# AUTH ROUTES
# ============================================================
@app.post("/register")
async def register(request: Request,
                   username: str = Form(...),
                   email: str = Form(...),
                   password: str = Form(...)):
    with get_db() as conn:
        cur = conn.cursor()

        cur.execute("SELECT 1 FROM users WHERE email=%s", (email,))
        if cur.fetchone():
            raise HTTPException(400, "Email exists")

        cur.execute("""
        INSERT INTO users (username, email, password_hash)
        VALUES (%s, %s, %s)
        """, (username, email, hash_password(password)))

        conn.commit()

    return {"message": "Registered"}

@app.post("/login")
async def login(request: Request,
                email: str = Form(...),
                password: str = Form(...)):
    with get_db() as conn:
        cur = conn.cursor()

        cur.execute("""
        SELECT user_id, username, email, password_hash, is_admin
        FROM users WHERE email=%s
        """, (email,))

        user = cur.fetchone()

    if not user or not verify_password(password, user[3]):
        raise HTTPException(401, "Invalid login")

    request.session["user"] = {
        "id": user[0],
        "username": user[1],
        "email": user[2],
        "is_admin": user[4]
    }

    return {"message": "Logged in"}

@app.post("/logout")
async def logout(request: Request):
    request.session.clear()
    return {"message": "Logged out"}

# ============================================================
# HEALTH CHECK (IMPORTANT FOR RENDER)
# ============================================================
@app.get("/health")
def health():
    return {"status": "ok"}

# ============================================================
# STATIC
# ============================================================
if os.path.exists(FRONTEND_DIR):
    app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")

# ============================================================
# RUN
# ============================================================
if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=int(os.environ.get("PORT", 10000)))