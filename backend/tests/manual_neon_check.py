
import os
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine, text

backend_dir = Path(__file__).resolve().parents[1]
load_dotenv(backend_dir / ".env")

database_url = os.environ["DATABASE_URL"]

# Use SQLAlchemy's psycopg 3 driver.
if database_url.startswith("postgresql://"):
    database_url = database_url.replace(
        "postgresql://",
        "postgresql+psycopg://",
        1,
    )

engine = create_engine(
    database_url,
    pool_pre_ping=True,
    connect_args={"connect_timeout": 10},
)

try:
    with engine.connect() as conn:
        result = conn.execute(
            text("SELECT current_database(), version()")
        ).one()

        print("Neon connection successful!")
        print("Database:", result[0])
        print("PostgreSQL:", result[1].split(",")[0])

finally:
    engine.dispose()
