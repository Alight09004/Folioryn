
from app.core.database import Base, engine
from app.models.book import Book

Base.metadata.create_all(bind=engine)

print("Database tables initialized.")
