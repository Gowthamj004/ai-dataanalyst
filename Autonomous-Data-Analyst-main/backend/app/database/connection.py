from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

DB_URL = (
    "mssql+pyodbc://sa:Ganga123@localhost/AutonomousDataAnalystDB"
    "%sdriver=ODBC+Driver+17+for+SQL+Server"
)

engine = create_engine(DB_URL)
SessionLocal = sessionmaker(bind=engine)

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
