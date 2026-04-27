import pyodbc

SERVER = "localhost"
DATABASE = "AutonomousDataAnalystDB"
USERNAME = "sa"
PASSWORD = "Ganga123"

connection_string = (
    "DRIVER={ODBC Driver 17 for SQL Server};"
    f"SERVER={SERVER};"
    f"DATABASE={DATABASE};"
    f"UID={USERNAME};"
    f"PWD={PASSWORD}"
)

def get_connection():
    return pyodbc.connect(connection_string)