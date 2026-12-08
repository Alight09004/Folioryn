# Trạng thái dự án — kiểm tra 2026-12-06

Branch `feature/phase-d2-frontend-auth`, HEAD `4657a3d`. Phase D2 và các sửa đổi alignment chưa commit. Giữ nguyên README, `.gitignore`, `.env` và các tệp người dùng. README có nội dung lịch sử chưa khớp code; dựa vào code, test và tài liệu này để xác định trạng thái hiện hành.

| Thành phần | Bằng chứng hiện có | Chưa được chứng minh |
| --- | --- | --- |
| Migration | Chuỗi Alembic 0001–0007; Neon `folioryn-dev` từng xác minh ở 0007 | Trạng thái Neon Primary hiện tại |
| Auth/ownership | Hai người dùng trong test tự động; Neon Dev có sách owner-scoped | Hardening để mở công khai |
| Ingestion | TXT/PDF/EPUB/DOCX parser, worker và test; TXT synthetic trên Dev vào trạng thái ready | OCR; sách 300–500 trang E2E; chất lượng reading order mọi PDF |
| Ngôn ngữ nguồn | Detector local trên normalized text lưu `en`/`vi`/`mul`/`und`; sách TXT Dev nhận `en` | Độ chính xác trên corpus đa ngôn ngữ lớn |
| Dịch | Ollama `qwen2.5:3b` trên Dev hoàn tất 1/1 unit và Reader lấy được bản dịch | Chất lượng văn học; nhiều chương thực tế |
| Search/citation | Qdrant local cách ly, Search HTTP 200 và nguồn citation HTTP 200 với sách thử | Tính đúng đắn citation cho mọi định dạng/long book |
| Book Chat | Prompt đã được sửa để so sánh câu hỏi Việt với nguồn Anh; HTTP Dev trả `answered` và 1 citation với câu hỏi tiếng Việt | Chất lượng RAG nhiều tình huống, đánh giá bằng con người |

Kiểm thử tự động mới nhất: backend `98 passed, 3 skipped` (bỏ test Neon Phase A cần opt-in), frontend typecheck và build pass. API `/health` và frontend `/library` đều HTTP 200. Smoke HTTP trên tài khoản/sách synthetic thuộc Neon Dev, local storage, Qdrant cách ly và Ollama đã qua empty library → upload → ingestion → dò ngôn ngữ → dịch → Reader → Search → citation → Chat → session persistence → chặn truy cập chéo. Book thử `e81f5281-543a-4a48-8646-1fc4e8b58646` còn lại để đối chiếu; không xóa dữ liệu. Công cụ browser báo browser access host unavailable, nên chưa xác minh thao tác UI bằng trình duyệt trong lượt này; kiểm thử HTTP không thay thế browser smoke.

Lỗi thực tế đã phát hiện trong kiểm thử Dev: Qdrant embedded không cho API và ingestion worker giữ hai client đồng thời; Search từng HTTP 500. Client hiện được đóng sau mỗi thao tác có khóa trong tiến trình; thử lại Search và citation trên Dev trả HTTP 200. Cách này chỉ phù hợp local development, chưa có benchmark cạnh tranh tải cao.

HTTP 422 được báo trước đây chưa có request/response trace để quy nguyên nhân chính xác. Request tạo translation job hiện trả 202; frontend đã hiển thị thông tin validation của FastAPI thay vì mã lỗi trống. Nếu 422 tái xuất, cần lưu route, request đã loại bỏ thông tin nhạy cảm, status và `detail` để xác định contract lỗi.

## Nợ và việc tiếp theo

P0: xác nhận chat/citation và refresh trong browser với tài khoản dev; điều tra 422 nếu tái xuất; hoàn thiện kiểm thử E2E với sách thực do người dùng sở hữu. P1: title/author extraction có provenance, Reader mode original/translated/bilingual, đánh giá bản dịch tiếng Việt bằng con người. P2: long-book benchmark, public security hardening, monitoring và deployment gate. Phase D3 tạm hoãn.
