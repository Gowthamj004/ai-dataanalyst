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
from psycopg2 import OperationalError, InterfaceError, DatabaseError
from fastapi import FastAPI, Request, UploadFile, File, Form, HTTPException, Query
from fastapi.responses import RedirectResponse, FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from passlib.context import CryptContext
from passlib.exc import UnknownHashError
from contextlib import contextmanager
from io import BytesIO
from pydantic import BaseModel


# ============================================================
# APP
# ============================================================
app = FastAPI(title="AI Data Analyst Pro")
app.add_middleware(
    SessionMiddleware,
    secret_key=os.environ.get("SESSION_SECRET", "super_secret_dev_key_123"),
    same_site="lax",
    https_only=True,  # set True behind HTTPS
)
@app.on_event("startup")
def startup():
    create_tables()
    init_admin()

# ============================================================
# LOGGING & INIT
# ============================================================
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)
logger = logging.getLogger("AI-DATA-ANALYST")
logger.info("🚀 AI Data Analyst Pro Backend Starting")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(os.path.dirname(BASE_DIR))
FRONTEND_DIR = os.path.join(PROJECT_ROOT, "frontend")
UPLOAD_DIR = os.path.join(PROJECT_ROOT, "uploads")
CHART_DIR = os.path.join(PROJECT_ROOT, "charts")

os.makedirs(UPLOAD_DIR, exist_ok=True)
os.makedirs(CHART_DIR, exist_ok=True)

logger.info(f"Frontend: {FRONTEND_DIR}")

# ============================================================
# PASSWORD HASHING
# ============================================================
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def hash_password(password: str) -> str:
    # Fix: bcrypt max length = 72 bytes
    password = password.encode("utf-8")[:72].decode("utf-8", errors="ignore")
    return pwd_context.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    try:
        password = password.encode("utf-8")[:72].decode("utf-8", errors="ignore")
        return pwd_context.verify(password, hashed)
    except (UnknownHashError, ValueError):
        return False

# ============================================================
# POSTGRES CONNECTION
# ============================================================
from urllib.parse import urlparse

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
        sslmode="require"   # 🔥 IMPORTANT FIX
    )

@contextmanager
def get_db():
    conn = None
    try:
        conn = get_connection()
        yield conn
    except OperationalError as e:
        logger.exception("Database connection failed")
        raise HTTPException(status_code=503, detail="Database unavailable") from e
    except Exception as e:
        print("DB ERROR:", str(e))   # shows in Render logs
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                logger.warning("Failed to close DB connection cleanly")

def create_tables():
    try:
        with get_db() as conn:
            cur = conn.cursor()

            # USERS TABLE
            cur.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id SERIAL PRIMARY KEY,
                username VARCHAR(50) UNIQUE,
                email TEXT UNIQUE,
                password_hash TEXT,
                created_at TIMESTAMP DEFAULT NOW(),
                is_admin BOOLEAN DEFAULT FALSE
            );
            """)

            # DATASETS TABLE
            cur.execute("""
            CREATE TABLE IF NOT EXISTS datasets (
                dataset_id SERIAL PRIMARY KEY,
                user_id INTEGER,
                dataset_name TEXT,
                uploaded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                is_processed BOOLEAN DEFAULT FALSE,
                row_count INTEGER,
                column_types TEXT,
                file_size_bytes INTEGER,
                tags TEXT,
                parent_dataset_id INTEGER,
                transformation_summary TEXT
            );
            """)

            # RECIPES TABLE
            cur.execute("""
            CREATE TABLE IF NOT EXISTS recipes (
                recipe_id SERIAL PRIMARY KEY,
                user_id INTEGER,
                name TEXT,
                description TEXT,
                steps_json TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            """)

            # DASHBOARDS TABLE
            cur.execute("""
            CREATE TABLE IF NOT EXISTS dashboards (
                dashboard_id SERIAL PRIMARY KEY,
                user_id INTEGER,
                name TEXT,
                description TEXT,
                config_json TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            """)

            conn.commit()
            print("✅ All tables created correctly")

    except Exception as e:
        print("❌ TABLE CREATION ERROR:", str(e))

# Ensure admin user exists in database
def init_admin():
    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute("SELECT user_id FROM users WHERE username = %s", ("admin",))
            row = cur.fetchone()
            if row:
                return
            admin_hash = hash_password("admin123")
            cur.execute(
                """
                INSERT INTO users (username, email, password_hash, created_at, is_admin)
                VALUES (%s, %s, %s, NOW(), TRUE)
                """,
                ("admin", "admin@example.com", admin_hash),
            )
            conn.commit()
        logger.info("✅ Admin user ensured in database")
    except HTTPException:
        # propagate if DB is down
        raise
    except Exception:
        logger.exception("Failed to initialize admin user")

# ============================================================
# Pydantic models for recipes & dashboards
# ============================================================
class RecipeStep(BaseModel):
    op: Literal[
        "dropna",
        "dedup",
        "fillna_num",
        "fillna_cat",
        "normalize",
        "standardize",
    ]
    params: Dict[str, Any] = {}


class RecipeCreate(BaseModel):
    name: str
    description: Optional[str] = None
    steps: List[RecipeStep]


class DashboardConfig(BaseModel):
    dataset_id: int
    charts: List[Dict[str, Any]]
    filters: Dict[str, Any] = {}


class DashboardCreate(BaseModel):
    name: str
    description: Optional[str] = None
    config: DashboardConfig




# ============================================================
# AUTH HELPERS
# ============================================================
def get_current_user(request: Request):
    user = request.session.get("user")
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return user


def get_admin_user(request: Request):
    user = get_current_user(request)
    if not user.get("is_admin"):
        raise HTTPException(status_code=403, detail="Admin access required")
    return user


# ============================================================
# PUBLIC ROUTES
# ============================================================
@app.get("/", response_class=HTMLResponse)
async def root():
    return RedirectResponse("/login.html")


@app.get("/login.html", response_class=HTMLResponse)
async def login_page():
    return FileResponse(os.path.join(FRONTEND_DIR, "login.html"))


@app.get("/register.html", response_class=HTMLResponse)
async def register_page():
    return FileResponse(os.path.join(FRONTEND_DIR, "register.html"))


# ============================================================
# AUTH ROUTES
# ============================================================
@app.post("/register")
async def register(
    request: Request,
    username: str = Form(...),
    email: str = Form(...),
    password: str = Form(...)
):
    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute("SELECT 1 FROM users WHERE email = %s", (email,))
            if cur.fetchone():
                raise HTTPException(400, "Email already exists")
            cur.execute("SELECT 1 FROM users WHERE username = %s", (username,))
            if cur.fetchone():
                raise HTTPException(400, "Username already exists")
            if len(password.encode("utf-8")) > 72:
                raise HTTPException(status_code=400, detail="Password too long (max 72 bytes)")
            pwd = hash_password(password)
            cur.execute(
                """
                INSERT INTO users (username, email, password_hash, created_at, is_admin)
                VALUES (%s, %s, %s, NOW(), FALSE)
                """,
                (username, email, pwd),
            )
            conn.commit()

            cur.execute(
                "SELECT user_id, username, email, is_admin FROM users WHERE email = %s",
                (email,),
            )
            user_row = cur.fetchone()

        request.session["user"] = {
            "id": int(user_row[0]),
            "username": user_row[1],
            "email": user_row[2],
            "is_admin": bool(user_row[3]),
        }

        return RedirectResponse("/index.html", status_code=303)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Registration failed")
        raise HTTPException(status_code=500, detail="Registration failed")


@app.post("/login")
async def login(
    request: Request,
    email: str = Form(...),
    password: str = Form(...)
):
    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT user_id, username, email, password_hash, is_admin FROM users WHERE email = %s",
                (email,),
            )
            user = cur.fetchone()
    except HTTPException:
        raise
    except Exception:
        logger.exception("Login DB query failed")
        raise HTTPException(status_code=500, detail="Login failed")

    if not user or not verify_password(password, user[3]):
        raise HTTPException(401, "Invalid credentials")

    request.session["user"] = {
        "id": int(user[0]),
        "username": user[1],
        "email": user[2],
        "is_admin": bool(user[4]),
    }

    return RedirectResponse(
        "/admin.html" if bool(user[4]) else "/index.html",
        status_code=303
    )


@app.post("/logout")
async def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login.html", status_code=303)


# ============================================================
# DASHBOARDS PAGES
# ============================================================
@app.get("/index.html", response_class=HTMLResponse)
async def user_dashboard(request: Request):
    user = get_current_user(request)
    if user["is_admin"]:
        return RedirectResponse("/admin.html")
    return FileResponse(os.path.join(FRONTEND_DIR, "index.html"))


@app.get("/admin.html", response_class=HTMLResponse)
async def admin_dashboard(request: Request):
    get_admin_user(request)
    return FileResponse(os.path.join(FRONTEND_DIR, "admin.html"))


# ============================================================
# USER APIs
# ============================================================
@app.get("/api/me")
async def api_me(request: Request):
    return request.session.get("user", {})


@app.get("/api/datasets")
async def api_datasets(request: Request):
    """
    Returns: { "raw": [...], "processed": [...] }
    Each dataset: {id, filename, rows, columns, is_processed, created_at, file_size_bytes, tags, parent_dataset_id, transformation_summary}
    """
    user = get_current_user(request)
    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT dataset_id,
                       dataset_name,
                       uploaded_at,
                       is_processed,
                       row_count,
                       column_types,
                       file_size_bytes,
                       tags,
                       parent_dataset_id,
                       transformation_summary
                FROM datasets
                WHERE user_id = %s
                ORDER BY uploaded_at DESC
                """,
                (user["id"],),
            )
            rows = cur.fetchall()
    except HTTPException:
        raise
    except Exception:
        logger.exception("Fetching datasets failed")
        raise HTTPException(status_code=500, detail="Failed to fetch datasets")

    raw = []
    processed = []
    for r in rows:
        dataset_id = int(r[0])
        filename = r[1]
        uploaded_at = r[2]
        is_processed = bool(r[3])
        row_count = r[4] if r[4] is not None else 0
        column_types_json = r[5]
        file_size = r[6] if r[6] is not None else 0
        tags = r[7]
        parent_id = r[8]
        transform_summary = r[9]

        user_dir = os.path.join(UPLOAD_DIR, str(user["id"]))
        path = os.path.join(user_dir, filename)
        if os.path.exists(path):
            try:
                df_head = pd.read_csv(path, nrows=1, low_memory=False)
                cols_str = ",".join(df_head.columns.tolist())
            except Exception:
                logger.warning("Failed reading dataset head for %s", filename)
                cols_str = ""
        else:
            cols_str = ""

        d = {
            "id": dataset_id,
            "filename": filename,
            "rows": row_count,
            "columns": cols_str,
            "is_processed": is_processed,
            "created_at": uploaded_at.isoformat() if uploaded_at else None,
            "file_size_bytes": file_size,
            "tags": tags,
            "parent_dataset_id": parent_id,
            "transformation_summary": transform_summary,
        }
        if is_processed:
            processed.append(d)
        else:
            raw.append(d)

    return {"raw": raw, "processed": processed}


# ============================================================
# FILE UPLOAD
# ============================================================
@app.post("/api/upload")
async def upload_file(request: Request, file: UploadFile = File(...)):
    """
    Accept CSV or Excel, convert Excel to CSV, and register the CSV dataset.
    """
    user = get_current_user(request)
    user_id = user["id"]

    filename = file.filename or ""
    lower_name = filename.lower()

    allowed_exts = (".csv", ".xlsx", ".xls")
    if not lower_name.endswith(allowed_exts):
        raise HTTPException(
            status_code=400,
            detail="Only CSV or Excel files (.csv, .xlsx, .xls) are allowed",
        )

    user_dir = os.path.join(UPLOAD_DIR, str(user_id))
    os.makedirs(user_dir, exist_ok=True)

    file_id = uuid.uuid4().hex[:8]

    if lower_name.endswith(".csv"):
        csv_name = f"{file_id}_{filename}"
    else:
        csv_name = f"{file_id}_converted_{filename}.csv"

    csv_path = os.path.join(user_dir, csv_name)

    raw_bytes = await file.read()

    try:
        if lower_name.endswith(".csv"):
            df = pd.read_csv(BytesIO(raw_bytes), low_memory=False)
            converted_from = None
        else:
            df = pd.read_excel(BytesIO(raw_bytes))
            converted_from = "excel"

        # large file safety: limit rows in memory-heavy context
        # full file still saved to disk via pandas to_csv
        df.to_csv(csv_path, index=False)

        columns = df.columns.tolist()
        rows = len(df)
        file_size = os.path.getsize(csv_path)

        col_types = {}
        for col in df.columns:
            dtype = str(df[col].dtype)
            if dtype.startswith(("int", "float")):
                col_types[col] = "numeric"
            elif dtype.startswith("datetime"):
                col_types[col] = "datetime"
            else:
                col_types[col] = "categorical"
        column_types_json = json.dumps(col_types)

        with get_db() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO datasets (
                    user_id,
                    dataset_name,
                    uploaded_at,
                    is_processed,
                    row_count,
                    column_types,
                    file_size_bytes,
                    tags,
                    parent_dataset_id,
                    transformation_summary
                )
                VALUES (%s, %s, NOW(), FALSE, %s, %s, %s, NULL, NULL, NULL)
                RETURNING dataset_id
                """,
                (
                    user_id,
                    csv_name,
                    rows,
                    column_types_json,
                    file_size,
                ),
            )
            row = cur.fetchone()
            conn.commit()

        if not row or row[0] is None:
            raise HTTPException(status_code=500, detail="Failed to create dataset")

        dataset_id = int(row[0])

        return {
            "file_id": file_id,
            "dataset_id": dataset_id,
            "filename": csv_name,
            "columns": columns,
            "rows": rows,
            "converted_from": converted_from,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Upload/convert failed")
        raise HTTPException(status_code=500, detail=f"Failed to process file: {e}")


# ============================================================
# DOWNLOAD
# ============================================================
@app.get("/api/download")
async def download(
    request: Request,
    dataset_id: int = Query(None),
    file_id: int = Query(None),
    format: str = Query("csv")
):
    dataset_id = dataset_id or file_id

    if not dataset_id:
        raise HTTPException(
            status_code=400,
            detail="dataset_id or file_id is required"
        )

    user = get_current_user(request)
    user_id = user["id"]

    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT dataset_name, user_id
                FROM datasets
                WHERE dataset_id = %s AND user_id = %s
                """,
                (dataset_id, user_id),
            )
            row = cur.fetchone()
    except HTTPException:
        raise
    except Exception:
        logger.exception("Download query failed")
        raise HTTPException(status_code=500, detail="Failed to locate dataset")

    if not row:
        raise HTTPException(status_code=404, detail="Dataset not found")

    dataset_name, owner_id = row[0], int(row[1])
    user_dir = os.path.join(UPLOAD_DIR, str(owner_id))
    path = os.path.join(user_dir, dataset_name)

    if not os.path.exists(path):
        raise HTTPException(status_code=500, detail="File missing on server")

    return FileResponse(
        path,
        media_type="text/csv",
        filename=dataset_name,
    )


# ============================================================
# PREPROCESSING API (versioning + metadata)
# ============================================================
@app.post("/api/preprocess")
async def preprocess_csv(
    request: Request,
    file_id: int = Form(...),
    dropna: bool = Form(False),
    normalize: bool = Form(False),
    dedup: bool = Form(False),
    fillna_num: bool = Form(False),
    fillna_cat: bool = Form(False),
    standardize: bool = Form(False),
):
    user = get_current_user(request)

    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT dataset_id, dataset_name, user_id
                FROM datasets
                WHERE dataset_id = %s AND user_id = %s
                """,
                (file_id, user["id"]),
            )
            row = cur.fetchone()
    except HTTPException:
        raise
    except Exception:
        logger.exception("Preprocess dataset lookup failed")
        raise HTTPException(status_code=500, detail="Failed to read dataset metadata")

    if not row:
        raise HTTPException(404, "Dataset not found")

    dataset_name = row[1]

    user_dir = os.path.join(UPLOAD_DIR, str(user["id"]))
    path = os.path.join(user_dir, dataset_name)
    if not os.path.exists(path):
        raise HTTPException(500, "File missing on server")

    try:
        df = pd.read_csv(path, low_memory=False, nrows=50000)
    except Exception:
        logger.exception("Failed reading CSV for preprocess")
        raise HTTPException(status_code=500, detail="Failed to read CSV")

    if fillna_num:
        num_cols = df.select_dtypes(include="number").columns
        for c in num_cols:
            mean_val = df[c].mean()
            df[c] = df[c].fillna(mean_val)

    if fillna_cat:
        cat_cols = df.select_dtypes(include=["object"]).columns
        for c in cat_cols:
            mode = df[c].mode(dropna=True)
            if not mode.empty:
                df[c] = df[c].fillna(mode.iloc[0])

    if dropna:
        df = df.dropna()
    if dedup:
        df = df.drop_duplicates()
    if normalize:
        num_cols = df.select_dtypes(include="number").columns
        for c in num_cols:
            col = df[c]
            min_v = col.min()
            max_v = col.max()
            if max_v != min_v:
                df[c] = (col - min_v) / (max_v - min_v)

    if standardize:
        num_cols = df.select_dtypes(include="number").columns
        for c in num_cols:
            col = df[c]
            mean_v = col.mean()
            std_v = col.std()
            if std_v != 0:
                df[c] = (col - mean_v) / std_v

    new_id = uuid.uuid4().hex[:8]
    new_filename = f"{new_id}_processed_{dataset_name}"
    new_path = os.path.join(user_dir, new_filename)
    try:
        df.to_csv(new_path, index=False)
    except Exception:
        logger.exception("Failed writing processed CSV")
        raise HTTPException(status_code=500, detail="Failed to write processed CSV")

    transformations = []
    if fillna_num:
        transformations.append("fillna_num")
    if fillna_cat:
        transformations.append("fillna_cat")
    if dropna:
        transformations.append("dropna")
    if dedup:
        transformations.append("dedup")
    if normalize:
        transformations.append("normalize")
    if standardize:
        transformations.append("standardize")
    transformation_summary = ", ".join(transformations) if transformations else "none"

    new_rows = len(df)
    new_size = os.path.getsize(new_path)

    col_types = {}
    for col in df.columns:
        dtype = str(df[col].dtype)
        if dtype.startswith(("int", "float")):
            col_types[col] = "numeric"
        elif dtype.startswith("datetime"):
            col_types[col] = "datetime"
        else:
            col_types[col] = "categorical"
    column_types_json = json.dumps(col_types)

    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO datasets (
                    user_id,
                    dataset_name,
                    uploaded_at,
                    is_processed,
                    row_count,
                    column_types,
                    file_size_bytes,
                    tags,
                    parent_dataset_id,
                    transformation_summary
                )
                VALUES (%s, %s, NOW(), TRUE, %s, %s, %s, NULL, %s, %s)
                """,
                (
                    user["id"],
                    new_filename,
                    new_rows,
                    column_types_json,
                    new_size,
                    file_id,
                    transformation_summary,
                ),
            )
            conn.commit()
    except HTTPException:
        raise
    except Exception:
        logger.exception("Failed inserting processed dataset metadata")
        raise HTTPException(status_code=500, detail="Failed to save processed dataset")

    return {"rows": len(df)}


# ============================================================
# CHART API (single-series)
# ============================================================
@app.get("/api/chart")
async def api_chart(
    request: Request,
    file_id: int,
    x: str,
    y: str,
    chart_type: str = Query("bar")
):
    user = get_current_user(request)

    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT dataset_id, dataset_name, user_id
                FROM datasets
                WHERE dataset_id = %s AND user_id = %s
                """,
                (file_id, user["id"]),
            )
            row = cur.fetchone()
    except HTTPException:
        raise
    except Exception:
        logger.exception("Chart dataset lookup failed")
        raise HTTPException(status_code=500, detail="Failed to load dataset")

    if not row:
        raise HTTPException(404, "Dataset not found")
    dataset_name = row[1]

    user_dir = os.path.join(UPLOAD_DIR, str(user["id"]))
    path = os.path.join(user_dir, dataset_name)
    if not os.path.exists(path):
        raise HTTPException(500, "File missing on server")

    try:
        df = pd.read_csv(path, low_memory=False, nrows=5000)
    except Exception:
        logger.exception("Failed reading CSV for chart")
        raise HTTPException(status_code=500, detail="Failed to read CSV")

    numeric_cols = df.select_dtypes(include="number").columns
    if y not in numeric_cols:
        raise HTTPException(400, "Y must be numeric")

    if x not in df.columns or y not in df.columns:
        raise HTTPException(400, "Invalid columns")

    labels = df[x].astype(str).head(500).tolist()
    values = df[y].head(500).tolist()

    return {
        "chart_type": chart_type,
        "labels": labels,
        "values": values,
    }


# ============================================================
# CHART API (multi-series)
# ============================================================
@app.get("/api/chart/multi")
async def api_chart_multi(
    request: Request,
    file_id: int,
    x: str,
    y: List[str] = Query(..., description="One or more numeric columns"),
    chart_type: str = Query("line"),
):
    """
    Multi-series chart: same X axis, multiple numeric Y columns.
    """
    user = get_current_user(request)

    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT dataset_id, dataset_name, user_id
                FROM datasets
                WHERE dataset_id = %s AND user_id = %s
                """,
                (file_id, user["id"]),
            )
            row = cur.fetchone()
    except HTTPException:
        raise
    except Exception:
        logger.exception("Chart multi dataset lookup failed")
        raise HTTPException(status_code=500, detail="Failed to load dataset")

    if not row:
        raise HTTPException(404, "Dataset not found")
    dataset_name = row[1]

    user_dir = os.path.join(UPLOAD_DIR, str(user["id"]))
    path = os.path.join(user_dir, dataset_name)
    if not os.path.exists(path):
        raise HTTPException(500, "File missing on server")

    try:
        df = pd.read_csv(path, low_memory=False, nrows=5000)
    except Exception:
        logger.exception("Failed reading CSV for multi-chart")
        raise HTTPException(status_code=500, detail="Failed to read CSV")

    if x not in df.columns:
        raise HTTPException(400, "Invalid X column")

    numeric_cols = df.select_dtypes(include="number").columns
    for col in y:
        if col not in df.columns or col not in numeric_cols:
            raise HTTPException(400, f"Y column '{col}' must be numeric")

    labels = df[x].astype(str).head(500).tolist()
    series = []
    for col in y:
        series.append(
            {
                "label": col,
                "values": df[col].head(500).tolist(),
            }
        )

    return {
        "chart_type": chart_type,
        "labels": labels,
        "series": series,
    }


# ============================================================
# PREVIEW API
# ============================================================
@app.get("/api/preview")
async def api_preview(
    request: Request,
    file_id: int,
    limit: int = Query(100)
):
    """
    Return first N rows of the dataset as JSON (for preview / table view).
    """
    user = get_current_user(request)

    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT dataset_id, dataset_name
                FROM datasets
                WHERE dataset_id = %s AND user_id = %s
                """,
                (file_id, user["id"]),
            )
            row = cur.fetchone()
    except HTTPException:
        raise
    except Exception:
        logger.exception("Preview dataset lookup failed")
        raise HTTPException(status_code=500, detail="Failed to load dataset")

    if not row:
        raise HTTPException(404, "Dataset not found")

    dataset_name = row[1]
    user_dir = os.path.join(UPLOAD_DIR, str(user["id"]))
    path = os.path.join(user_dir, dataset_name)
    if not os.path.exists(path):
        raise HTTPException(500, "File missing on server")

    limit = max(1, min(limit, 1000))
    try:
        df_sample = pd.read_csv(path, low_memory=False, nrows=limit)
    except Exception:
        logger.exception("Failed reading CSV for preview")
        raise HTTPException(status_code=500, detail="Failed to read CSV")

    records = df_sample.to_dict(orient="records")

    return {
        "columns": df_sample.columns.tolist(),
        "rows": records,
        "total_rows": len(records),
        "limit": limit,
    }


# ============================================================
# ADMIN APIs
# ============================================================
@app.get("/admin/stats")
async def admin_stats(request: Request):
    get_admin_user(request)
    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM users")
            users = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM datasets")
            datasets = cur.fetchone()[0]
    except HTTPException:
        raise
    except Exception:
        logger.exception("Admin stats query failed")
        raise HTTPException(status_code=500, detail="Failed to fetch stats")
    return {"users": users, "datasets": datasets}


@app.get("/admin/users")
async def admin_users(request: Request):
    get_admin_user(request)
    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT user_id, username, email, is_admin, created_at FROM users"
            )
            rows = cur.fetchall()
    except HTTPException:
        raise
    except Exception:
        logger.exception("Admin users query failed")
        raise HTTPException(status_code=500, detail="Failed to fetch users")

    result = []
    for r in rows:
        result.append(
            {
                "id": int(r[0]),
                "username": r[1],
                "email": r[2],
                "is_admin": bool(r[3]),
                "created_at": r[4].isoformat() if r[4] else None,
            }
        )
    return result


@app.get("/admin/datasets")
async def admin_datasets(request: Request):
    get_admin_user(request)
    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT dataset_id, user_id, dataset_name, uploaded_at, is_processed FROM datasets"
            )
            rows = cur.fetchall()
    except HTTPException:
        raise
    except Exception:
        logger.exception("Admin datasets query failed")
        raise HTTPException(status_code=500, detail="Failed to fetch datasets")

    result = []
    for r in rows:
        result.append(
            {
                "id": int(r[0]),
                "user_id": int(r[1]),
                "filename": r[2],
                "rows": 0,
                "is_processed": bool(r[4]),
                "created_at": r[3].isoformat() if r[3] else None,
            }
        )
    return result


# ============================================================
# ADMIN USER DATASETS + DELETE USER
# ============================================================
@app.get("/admin/user/{user_id}/datasets")
async def admin_user_datasets(request: Request, user_id: int):
    get_admin_user(request)
    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT dataset_id, user_id, dataset_name, uploaded_at, is_processed
                FROM datasets
                WHERE user_id = %s
                ORDER BY uploaded_at DESC
                """,
                (user_id,),
            )
            rows = cur.fetchall()
    except HTTPException:
        raise
    except Exception:
        logger.exception("Admin user datasets query failed")
        raise HTTPException(status_code=500, detail="Failed to fetch user datasets")

    result = []
    for r in rows:
        result.append(
            {
                "id": int(r[0]),
                "user_id": int(r[1]),
                "filename": r[2],
                "rows": 0,
                "is_processed": bool(r[4]),
                "created_at": r[3].isoformat() if r[3] else None,
            }
        )
    return result


@app.delete("/admin/delete-user/{user_id}")
async def admin_delete_user(request: Request, user_id: int):
    get_admin_user(request)
    current = request.session.get("user")
    if current and current.get("id") == user_id:
        raise HTTPException(400, "Cannot delete current admin user")

    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute("DELETE FROM datasets WHERE user_id = %s", (user_id,))
            cur.execute("DELETE FROM users WHERE user_id = %s", (user_id,))
            conn.commit()
    except HTTPException:
        raise
    except Exception:
        logger.exception("Admin delete user failed")
        raise HTTPException(status_code=500, detail="Failed to delete user")

    return {"detail": "User and datasets deleted"}


# ============================================================
# HISTORY API
# ============================================================
@app.get("/api/history")
async def api_history(request: Request):
    user = get_current_user(request)
    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT dataset_id, dataset_name, uploaded_at, is_processed
                FROM datasets
                WHERE user_id = %s
                ORDER BY uploaded_at DESC
                """,
                (user["id"],),
            )
            rows = cur.fetchall()
    except HTTPException:
        raise
    except Exception:
        logger.exception("History fetch failed")
        raise HTTPException(status_code=500, detail="Failed to fetch history")

    history = []
    for r in rows:
        status = "processed" if bool(r[3]) else "uploaded"
        history.append(
            {
                "id": int(r[0]),
                "filename": r[1],
                "rows": 0,
                "is_processed": bool(r[3]),
                "date": r[2].isoformat() if r[2] else None,
                "status": status,
            }
        )
    return {"history": history}


@app.get("/debug/users")
async def debug_users():
    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT user_id, username, email, is_admin, created_at FROM users"
            )
            rows = cur.fetchall()
    except HTTPException:
        raise
    except Exception:
        logger.exception("Debug users failed")
        raise HTTPException(status_code=500, detail="Failed to fetch users")

    users = []
    for r in rows:
        users.append(
            {
                "user_id": int(r[0]),
                "username": r[1],
                "email": r[2],
                "is_admin": bool(r[3]),
                "created_at": r[4].isoformat() if r[4] else None,
            }
        )
    return {"users": users}


@app.get("/debug/datasets")
async def debug_datasets():
    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT dataset_id, user_id, dataset_name, uploaded_at, is_processed
                FROM datasets
                ORDER BY uploaded_at DESC
                """
            )
            rows = cur.fetchall()
    except HTTPException:
        raise
    except Exception:
        logger.exception("Debug datasets failed")
        raise HTTPException(status_code=500, detail="Failed to fetch datasets")

    datasets = []
    for r in rows:
        datasets.append(
            {
                "dataset_id": int(r[0]),
                "user_id": int(r[1]),
                "dataset_name": r[2],
                "uploaded_at": r[3].isoformat() if r[3] else None,
                "is_processed": bool(r[4]),
            }
        )
    return {"datasets": datasets}


# ============================================================
# DESCRIBE + INSIGHTS
# ============================================================
@app.get("/api/describe")
async def api_describe(
    request: Request,
    file_id: int,
):
    user = get_current_user(request)

    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT dataset_id, dataset_name
                FROM datasets
                WHERE dataset_id = %s AND user_id = %s
                """,
                (file_id, user["id"]),
            )
            row = cur.fetchone()
    except HTTPException:
        raise
    except Exception:
        logger.exception("Describe dataset lookup failed")
        raise HTTPException(status_code=500, detail="Failed to load dataset")

    if not row:
        raise HTTPException(404, "Dataset not found")

    dataset_name = row[1]

    user_dir = os.path.join(UPLOAD_DIR, str(user["id"]))
    path = os.path.join(user_dir, dataset_name)
    if not os.path.exists(path):
        raise HTTPException(500, "File missing on server")

    try:
        df = pd.read_csv(path, low_memory=False, nrows=50000)
    except Exception:
        logger.exception("Failed reading CSV for describe")
        raise HTTPException(status_code=500, detail="Failed to read CSV")

    num_df = df.select_dtypes(include="number")
    numeric_columns = list(num_df.columns)

    desc = num_df.describe() if not num_df.empty else pd.DataFrame()
    numeric_stats: Dict[str, Dict[str, Optional[float]]] = {}
    for col in desc.columns:
        col_stats = desc[col]
        numeric_stats[col] = {
            "count": float(col_stats.get("count", 0.0)),
            "mean": float(col_stats.get("mean", 0.0)) if pd.notna(col_stats.get("mean", None)) else None,
            "std": float(col_stats.get("std", 0.0)) if pd.notna(col_stats.get("std", None)) else None,
            "min": float(col_stats.get("min", 0.0)) if pd.notna(col_stats.get("min", None)) else None,
            "max": float(col_stats.get("max", 0.0)) if pd.notna(col_stats.get("max", None)) else None,
        }

    num_summary = df.describe(include=["number"]).to_dict() if not df.select_dtypes(include="number").empty else {}
    obj_summary = df.describe(include=["object"]).to_dict() if not df.select_dtypes(include=["object"]).empty else {}

    total_rows = len(df)
    missing_pct: Dict[str, float] = {}
    if total_rows > 0:
        missing = df.isna().sum()
        for col, miss in missing.items():
            missing_pct[col] = float(miss) * 100.0 / float(total_rows)

    column_types: Dict[str, str] = {}
    date_columns: List[str] = []
    for col in df.columns:
        dtype = str(df[col].dtype)
        if dtype.startswith("int") or dtype.startswith("float"):
            column_types[col] = "numeric"
        elif dtype.startswith("datetime"):
            column_types[col] = "datetime"
            date_columns.append(col)
        else:
            column_types[col] = "categorical"

    for col in df.columns:
        if column_types[col] != "categorical":
            continue
        try:
            sample = df[col].dropna().astype(str).head(20)
            parsed = pd.to_datetime(sample, errors="coerce", format="mixed")
            if parsed.notna().mean() > 0.7 and col not in date_columns:
                date_columns.append(col)
                column_types[col] = "datetime"
        except Exception:
            continue

    corr_matrix: Dict[str, Dict[str, float]] = {}
    numeric_cols = num_df.columns
    if len(numeric_cols) > 1:
        corr_df = num_df.corr(numeric_only=True)
        corr_matrix = corr_df.to_dict()

    outliers: Dict[str, int] = {}
    for col in numeric_cols:
        series = df[col].dropna()
        if series.empty:
            outliers[col] = 0
            continue
        q1 = series.quantile(0.25)
        q3 = series.quantile(0.75)
        iqr = q3 - q1
        if iqr == 0:
            outliers[col] = 0
            continue
        lower = q1 - 1.5 * iqr
        upper = q3 + 1.5 * iqr
        outliers[col] = int(((series < lower) | (series > upper)).sum())

    return {
        "numeric": num_summary,
        "categorical": obj_summary,
        "missing_pct": missing_pct,
        "row_count": total_rows,
        "column_types": column_types,
        "correlations": corr_matrix,
        "outliers": outliers,
        "numeric_columns": numeric_columns,
        "numeric_stats": numeric_stats,
        "date_columns": date_columns,
    }


@app.get("/api/insights")
async def api_insights(
    request: Request,
    file_id: int,
):
    user = get_current_user(request)

    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT dataset_id, dataset_name
                FROM datasets
                WHERE dataset_id = %s AND user_id = %s
                """,
                (file_id, user["id"]),
            )
            row = cur.fetchone()
    except HTTPException:
        raise
    except Exception:
        logger.exception("Insights dataset lookup failed")
        raise HTTPException(status_code=500, detail="Failed to load dataset")

    if not row:
        raise HTTPException(404, "Dataset not found")

    dataset_name = row[1]
    user_dir = os.path.join(UPLOAD_DIR, str(user["id"]))
    path = os.path.join(user_dir, dataset_name)
    if not os.path.exists(path):
        raise HTTPException(500, "File missing on server")

    try:
        df = pd.read_csv(path, low_memory=False, nrows=50000)
    except Exception:
        logger.exception("Failed reading CSV for insights")
        raise HTTPException(status_code=500, detail="Failed to read CSV")

    num_summary = df.describe(include=["number"]).to_dict() if not df.select_dtypes(include="number").empty else {}
    obj_summary = df.describe(include=["object"]).to_dict() if not df.select_dtypes(include=["object"]).empty else {}

    total_rows = len(df)
    missing_pct: Dict[str, float] = {}
    if total_rows > 0:
        missing = df.isna().sum()
        for col, miss in missing.items():
            missing_pct[col] = float(miss) * 100.0 / float(total_rows)

    column_types: Dict[str, str] = {}
    for col in df.columns:
        dtype = str(df[col].dtype)
        if dtype.startswith("int") or dtype.startswith("float"):
            column_types[col] = "numeric"
        elif dtype.startswith("datetime"):
            column_types[col] = "datetime"
        else:
            column_types[col] = "categorical"

    corr_matrix: Dict[str, Dict[str, float]] = {}
    numeric_cols = df.select_dtypes(include="number").columns
    if len(numeric_cols) > 1:
        corr_df = df[numeric_cols].corr(numeric_only=True)
        corr_matrix = corr_df.to_dict()

    outliers: Dict[str, int] = {}
    for col in numeric_cols:
        series = df[col].dropna()
        if series.empty:
            outliers[col] = 0
            continue
        q1 = series.quantile(0.25)
        q3 = series.quantile(0.75)
        iqr = q3 - q1
        if iqr == 0:
            outliers[col] = 0
            continue
        lower = q1 - 1.5 * iqr
        upper = q3 + 1.5 * iqr
        outliers[col] = int(((series < lower) | (series > upper)).sum())

    insights: List[str] = []

    for col, pct in missing_pct.items():
        if pct >= 30:
            insights.append(f"Column '{col}' has high missing values ({pct:.1f}%).")
        elif pct >= 10:
            insights.append(f"Column '{col}' has moderate missing values ({pct:.1f}%).")

    for c1, row_corr in corr_matrix.items():
        for c2, r in row_corr.items():
            if c1 >= c2:
                continue
            if r is None:
                continue
            if abs(r) >= 0.7:
                direction = "positively" if r > 0 else "negatively"
                insights.append(
                    f"Columns '{c1}' and '{c2}' are strongly {direction} correlated (r = {r:.2f})."
                )

    for col, count in outliers.items():
        if total_rows > 0:
            pct_o = (count / total_rows) * 100.0
            if pct_o >= 5:
                insights.append(
                    f"Column '{col}' has about {pct_o:.1f}% outliers (using 1.5×IQR)."
                )

    if isinstance(obj_summary, dict):
        for col, stats in obj_summary.items():
            try:
                top_val = stats.get("top")
                freq = stats.get("freq")
                count = stats.get("count", 0)
                if top_val is not None and count:
                    share = (freq / count) * 100.0
                    if share >= 60:
                        insights.append(
                            f"In column '{col}', value '{top_val}' dominates with {share:.1f}% of rows."
                        )
            except Exception:
                continue

    return {
        "row_count": total_rows,
        "column_types": column_types,
        "insights": insights,
    }


# ============================================================
# RECIPE APIs (list + create + run)
# ============================================================
@app.get("/api/recipes")
async def list_recipes(request: Request):
    user = get_current_user(request)
    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT recipe_id, name, description, steps_json, created_at
                FROM recipes
                WHERE user_id = %s
                ORDER BY created_at DESC
                """,
                (user["id"],),
            )
            rows = cur.fetchall()
    except HTTPException:
        raise
    except Exception:
        logger.exception("List recipes failed")
        raise HTTPException(status_code=500, detail="Failed to fetch recipes")

    out = []
    for r in rows:
        out.append(
            {
                "id": int(r[0]),
                "name": r[1],
                "description": r[2],
                "steps": json.loads(r[3]),
                "created_at": r[4].isoformat() if r[4] else None,
            }
        )
    return out


@app.post("/api/recipes")
async def create_recipe(request: Request, payload: RecipeCreate):
    user = get_current_user(request)
    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO recipes (user_id, name, description, steps_json)
                VALUES (%s, %s, %s, %s)
                RETURNING recipe_id
                """,
                (
                    user["id"],
                    payload.name,
                    payload.description,
                    json.dumps([s.dict() for s in payload.steps]),
                ),
            )
            row = cur.fetchone()
            conn.commit()
    except HTTPException:
        raise
    except Exception:
        logger.exception("Create recipe failed")
        raise HTTPException(status_code=500, detail="Failed to create recipe")
    return {"id": int(row[0])}


@app.post("/api/recipes/{recipe_id}/run")
async def run_recipe(
    request: Request,
    recipe_id: int,
    dataset_id: int = Form(...),
):
    """
    Apply a saved recipe (pipeline of steps) to a dataset, producing a new versioned dataset.
    """
    user = get_current_user(request)

    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT user_id, steps_json
                FROM recipes
                WHERE recipe_id = %s AND user_id = %s
                """,
                (recipe_id, user["id"]),
            )
            row = cur.fetchone()
    except HTTPException:
        raise
    except Exception:
        logger.exception("Run recipe lookup failed")
        raise HTTPException(status_code=500, detail="Failed to load recipe")

    if not row:
        raise HTTPException(404, "Recipe not found")

    steps_json = row[1]
    try:
        steps_raw = json.loads(steps_json)
        steps = [RecipeStep(**s) for s in steps_raw]
    except Exception:
        raise HTTPException(500, "Recipe steps are invalid")

    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT dataset_id, dataset_name
                FROM datasets
                WHERE dataset_id = %s AND user_id = %s
                """,
                (dataset_id, user["id"]),
            )
            row = cur.fetchone()
    except HTTPException:
        raise
    except Exception:
        logger.exception("Run recipe dataset lookup failed")
        raise HTTPException(status_code=500, detail="Failed to load dataset")

    if not row:
        raise HTTPException(404, "Dataset not found")

    dataset_name = row[1]
    user_dir = os.path.join(UPLOAD_DIR, str(user["id"]))
    path = os.path.join(user_dir, dataset_name)
    if not os.path.exists(path):
        raise HTTPException(500, "File missing on server")

    try:
        df = pd.read_csv(path, low_memory=False, nrows=50000)
    except Exception:
        logger.exception("Failed reading CSV for run recipe")
        raise HTTPException(status_code=500, detail="Failed to read CSV")

    for step in steps:
        if step.op == "fillna_num":
            num_cols = df.select_dtypes(include="number").columns
            for c in num_cols:
                mean_val = df[c].mean()
                df[c] = df[c].fillna(mean_val)

        elif step.op == "fillna_cat":
            cat_cols = df.select_dtypes(include=["object"]).columns
            for c in cat_cols:
                mode = df[c].mode(dropna=True)
                if not mode.empty:
                    df[c] = df[c].fillna(mode.iloc[0])

        elif step.op == "dropna":
            df = df.dropna()

        elif step.op == "dedup":
            df = df.drop_duplicates()

        elif step.op == "normalize":
            num_cols = df.select_dtypes(include="number").columns
            for c in num_cols:
                col = df[c]
                min_v = col.min()
                max_v = col.max()
                if max_v != min_v:
                    df[c] = (col - min_v) / (max_v - min_v)

        elif step.op == "standardize":
            num_cols = df.select_dtypes(include="number").columns
            for c in num_cols:
                col = df[c]
                mean_v = col.mean()
                std_v = col.std()
                if std_v != 0:
                    df[c] = (col - mean_v) / std_v

    new_id = uuid.uuid4().hex[:8]
    new_filename = f"{new_id}_recipe_{dataset_name}"
    new_path = os.path.join(user_dir, new_filename)
    try:
        df.to_csv(new_path, index=False)
    except Exception:
        logger.exception("Failed writing CSV for run recipe")
        raise HTTPException(status_code=500, detail="Failed to write CSV")

    new_rows = len(df)
    new_size = os.path.getsize(new_path)

    col_types = {}
    for col in df.columns:
        dtype = str(df[col].dtype)
        if dtype.startswith(("int", "float")):
            col_types[col] = "numeric"
        elif dtype.startswith("datetime"):
            col_types[col] = "datetime"
        else:
            col_types[col] = "categorical"
    column_types_json = json.dumps(col_types)

    transformation_summary = f"recipe:{recipe_id}"

    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO datasets (
                    user_id,
                    dataset_name,
                    uploaded_at,
                    is_processed,
                    row_count,
                    column_types,
                    file_size_bytes,
                    tags,
                    parent_dataset_id,
                    transformation_summary
                )
                VALUES (%s, %s, NOW(), TRUE, %s, %s, %s, NULL, %s, %s)
                RETURNING dataset_id
                """,
                (
                    user["id"],
                    new_filename,
                    new_rows,
                    column_types_json,
                    new_size,
                    dataset_id,
                    transformation_summary,
                ),
            )
            row = cur.fetchone()
            conn.commit()
    except HTTPException:
        raise
    except Exception:
        logger.exception("Failed inserting recipe output dataset")
        raise HTTPException(status_code=500, detail="Failed to save recipe result")

    new_dataset_id = int(row[0])

    return {
        "dataset_id": new_dataset_id,
        "filename": new_filename,
        "rows": new_rows,
        "parent_dataset_id": dataset_id,
        "transformation_summary": transformation_summary,
    }


# ============================================================
# DASHBOARD APIs
# ============================================================
@app.get("/api/dashboards")
async def list_dashboards(request: Request):
    user = get_current_user(request)
    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT dashboard_id, name, description, config_json, created_at, updated_at
                FROM dashboards
                WHERE user_id = %s
                ORDER BY created_at DESC
                """,
                (user["id"],),
            )
            rows = cur.fetchall()
    except HTTPException:
        raise
    except Exception:
        logger.exception("List dashboards failed")
        raise HTTPException(status_code=500, detail="Failed to fetch dashboards")

    out = []
    for r in rows:
        out.append(
            {
                "id": int(r[0]),
                "name": r[1],
                "description": r[2],
                "config": json.loads(r[3]),
                "created_at": r[4].isoformat() if r[4] else None,
                "updated_at": r[5].isoformat() if r[5] else None,
            }
        )
    return out


@app.post("/api/dashboards")
async def create_dashboard(request: Request, payload: DashboardCreate):
    user = get_current_user(request)
    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO dashboards (user_id, name, description, config_json)
                VALUES (%s, %s, %s, %s)
                RETURNING dashboard_id
                """,
                (
                    user["id"],
                    payload.name,
                    payload.description,
                    json.dumps(payload.config.dict()),
                ),
            )
            row = cur.fetchone()
            conn.commit()
    except HTTPException:
        raise
    except Exception:
        logger.exception("Create dashboard failed")
        raise HTTPException(status_code=500, detail="Failed to create dashboard")
    return {"id": int(row[0])}


@app.get("/api/dashboards/{dashboard_id}")
async def get_dashboard(request: Request, dashboard_id: int):
    user = get_current_user(request)
    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT dashboard_id, user_id, name, description, config_json
                FROM dashboards
                WHERE dashboard_id = %s AND user_id = %s
                """,
                (dashboard_id, user["id"]),
            )
            row = cur.fetchone()
    except HTTPException:
        raise
    except Exception:
        logger.exception("Get dashboard failed")
        raise HTTPException(status_code=500, detail="Failed to fetch dashboard")

    if not row:
        raise HTTPException(404, "Dashboard not found")

    return {
        "id": int(row[0]),
        "name": row[2],
        "description": row[3],
        "config": json.loads(row[4]),
    }


# ============================================================
# STATIC FILES
# ============================================================
if os.path.exists(FRONTEND_DIR):
    app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")

app.mount("/charts", StaticFiles(directory=CHART_DIR), name="charts")

# ============================================================
# RUN
# ============================================================
import os

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 10000))
    )