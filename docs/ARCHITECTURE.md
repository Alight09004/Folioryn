# Kiến trúc đang tồn tại

`frontend/` là Next.js 16 + React 19 + TypeScript; API client gọi `/backend/*` qua Next rewrite đến FastAPI. FastAPI ở `backend/app/main.py`; route auth, storage, ingestion, translation, jobs, retrieval, chat trong `app/routers/`. PostgreSQL/SQLAlchemy 2.x lưu Book, structure, revisions, memory, jobs và sessions. Alembic chain hiện là `0001 → … → 0007`; không chỉnh các revision đã áp dụng.

Upload D1 (`POST /ingestion/upload`) ghi Book và IngestionJob trước, lưu original theo `Book.storage_key`. `app.ingestion_worker` claim job bằng lease, tải từ object store, parser TXT/EPUB/PDF/DOCX → normalized UTF-8 + manifest → Chapter/SourceUnit/DocumentBlock/RetrievalChunk → embedding local → Qdrant batch upsert. `Book.normalized_storage_key`, canonical hash/version và source offsets nối extraction với translation. `app.services.source_language` phát hiện ngôn ngữ trên text đã chuẩn hóa; `und`/`mul` là kết quả thận trọng. Legacy `POST /storage/upload` còn contract TXT riêng.

Người dùng tạo `TranslationJob` qua API; `app.worker` claim theo PostgreSQL lease/fencing, dịch tuần tự chapter bằng Ollama hoặc provider cấu hình, lưu TranslationRevision theo unit và fingerprint, tạo recap/proposal; memory được duyệt có ưu tiên cao hơn gợi ý. Frontend hiện dùng identifier backend `Vietnamese` cho job và Reader. Reader đọc source span từ normalized object và revision theo `SourceUnit.id`.

Search dùng Sentence Transformers local + Qdrant; filter owner/book trong truy vấn. Chat lấy excerpt rồi gọi provider và chỉ chấp nhận citation ID có trong context. Auth dùng opaque HttpOnly session cookie; `authenticated_db` và `owned_book` kiểm tra owner. Local dev có `STORAGE_BACKEND=local`, `QDRANT_PATH` riêng; production R2/Qdrant không được dùng làm test.

## Ranh giới hiện tại

Đây là private development MVP. Authentication chưa có email verification/account recovery/rate limiting; chưa có public deployment gate. PDF reading order và OCR là giới hạn extraction. Qdrant embedded phù hợp dev, không phải bằng chứng tải đồng thời lớn. API và worker đồng bộ qua DB, không Redis/Celery. Quality evaluation thực với nhiều chương và reviewer người vẫn cần làm.
