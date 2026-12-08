# Trạng thái dự án — kiểm tra 2026-12-07

Branch `feature/phase-d1-1-document-intelligence` bắt đầu từ checkpoint D2/alignment `a4e9149`; xem Git HEAD để biết commit D1.1 hiện tại. Giữ nguyên README, `.gitignore`, `.env` và các tệp người dùng. README có nội dung lịch sử chưa khớp code; dựa vào code, test và tài liệu này để xác định trạng thái hiện hành.

| Thành phần | Bằng chứng hiện có | Chưa được chứng minh |
| --- | --- | --- |
| Migration | Chuỗi Alembic 0001–0008; Neon `folioryn-dev` áp dụng 0008 và `alembic check` sạch sau khi model khớp index 0006 | Trạng thái Neon Primary hiện tại |
| Auth/ownership | Hai người dùng trong test tự động; Neon Dev có sách owner-scoped | Hardening để mở công khai |
| Ingestion | TXT/PDF/EPUB/DOCX parser, worker; PDF D1.1 OCR chọn lọc, page checkpoint; Maurice 56/56 trang và PDF scan synthetic Dev đều READY | Sách scan 300–500 trang E2E; reading order/accuracy trên corpus khó, sandbox native |
| Ngôn ngữ nguồn | Detector local trên normalized text lưu `en`/`vi`/`mul`/`und`; sách TXT Dev nhận `en` | Độ chính xác trên corpus đa ngôn ngữ lớn |
| Dịch | Ollama `qwen2.5:3b` trên Dev hoàn tất 1/1 unit và Reader lấy được bản dịch | Chất lượng văn học; nhiều chương thực tế |
| Search/citation | Qdrant local cách ly, Search HTTP 200 và nguồn citation HTTP 200 với sách thử | Tính đúng đắn citation cho mọi định dạng/long book |
| Book Chat | Prompt đã được sửa để so sánh câu hỏi Việt với nguồn Anh; HTTP Dev trả `answered` và 1 citation với câu hỏi tiếng Việt | Chất lượng RAG nhiều tình huống, đánh giá bằng con người |

Kiểm thử tự động D1.1 mới nhất: backend `111 passed, 3 skipped`, focused OCR `13 passed`; frontend typecheck và build pass. Smoke HTTP Dev mới với PDF scan synthetic đi qua đăng ký → upload → OCR → 1/1 page checkpoint → 1/1 chunk index → phát hiện `en` → Ollama dịch 1/1 unit → Reader 1/1 cặp → Search/citation trang 1 → Chat có một citation → chặn truy cập chéo. Book thử D1.1 `747f9600-202f-40a2-93f2-a35d10a70d32` và tài khoản test liên quan được giữ để đối chiếu; không xóa dữ liệu. Book thử D2 `e81f5281-543a-4a48-8646-1fc4e8b58646` vẫn còn. Đây là HTTP/worker smoke, chưa phải browser smoke.

Maurice Maeterlinck book Dev được phục hồi đúng một Book record từ `ocr_required`: 56/56 page checkpoints, trang 1–2 OCR, 54 trang native, 7 chapters, 112 SourceUnits, 240/240 Qdrant chunks, source language `en`. Search owner-filtered trả page locator; đầu/giữa/cuối chunk ở trang 1/30/56. Không xóa original hay vector cũ. Benchmark read-only với code cuối trên file 56 trang: 6,8 giây parser+OCR+canonical, parent peak RSS 89,57 MiB (baseline 58,04 MiB); OCR child ở pilot synthetic 74–86 MiB. English/Vietnamese/French/historical-style/rotated synthetic mỗi loại CER/WER 0 trong pilot nhỏ; không suy rộng sang lịch sử scan xấu. Full ingestion duration và benchmark 300–500 trang scan chưa có bằng chứng.

Phép thử crash/restart riêng trên Neon Dev: PDF scan synthetic bị ngắt sau khi commit artifact + checkpoint trang; lease test-owned hết hạn, worker mới tái sử dụng đúng một artifact, không thêm page row và token cũ bị fence; job sau đó READY. Book test `3705ec35-30ea-4caa-b75a-4fe182519502` giữ nguyên để đối chiếu. Thử render font cục bộ phát hiện Georgia Windows không có nhiều glyph tiếng Việt, còn Cambria/Times New Roman có; 4 revision Dev mẫu đều NFC, không có U+FFFD. CSS tiêu đề/Reader đổi font stack sang Cambria. Chưa có browser smoke vì công cụ browser trả `browser access host unavailable`, dù API health, database-backed login probe và frontend localhost đều phản hồi đúng.

Qdrant idempotency real-service trên đúng sách synthetic OCR: upsert lại một point có ID deterministic trong local collection cách ly, số point của book trước/sau đều bằng 1. Đây là bằng chứng hẹp cho một point, chưa phải benchmark concurrency hoặc long-book.

Đo retrieval trên sách test một chunk: cold process 2,798 giây (gồm load embedding model), warm 0,334 giây, cùng một owner-filtered hit. 56 artifact JSON trang Maurice chiếm 198.523 bytes; original 1.619.912 bytes; thư mục tạm trống sau job, nhưng peak temporary disk chưa đo. API Dev `127.0.0.1:8000`, hai worker và frontend `127.0.0.1:3000` đang chạy; health/frontend HTTP 200 và login probe dùng database trả HTTP 401 đúng kỳ vọng. Không có browser smoke vì host công cụ không khả dụng.

Lỗi thực tế đã phát hiện trong kiểm thử Dev: Qdrant embedded không cho API và ingestion worker giữ hai client đồng thời; Search từng HTTP 500. Client hiện được đóng sau mỗi thao tác có khóa trong tiến trình; thử lại Search và citation trên Dev trả HTTP 200. Cách này chỉ phù hợp local development, chưa có benchmark cạnh tranh tải cao.

HTTP 422 được báo trước đây chưa có request/response trace để quy nguyên nhân chính xác. Request tạo translation job hiện trả 202; frontend đã hiển thị thông tin validation của FastAPI thay vì mã lỗi trống. Nếu 422 tái xuất, cần lưu route, request đã loại bỏ thông tin nhạy cảm, status và `detail` để xác định contract lỗi.

## D1.1 final acceptance update — 2026-12-07

Các phép đo mới trên Neon `folioryn-dev`, object storage local và Qdrant cách ly: PDF scan synthetic 120 trang hoàn thành 120/120 checkpoint và 36/36 vector trong 211,13 giây; tiến trình benchmark đạt RSS 1.012,74 MiB, Tesseract child tối đa 105,69 MiB và thư mục tạm tối đa 10,91 MiB. PDF synthetic 300 trang hoàn thành 300/300 checkpoint, 92/92 vector trong 507,23 giây; không có phép đo RSS đầy đủ cho lượt này vì worker khác đã claim job. Đây là tài liệu tổng hợp ít chữ, chưa chứng minh hiệu năng trên sách scan lịch sử dày chữ.

Benchmark OCR PDF có ground truth: low-resolution English CER 1,43%/WER 8,33%; noise/blur 0,68%/4,17%; skew 6° 35,14%/50%; mixed Vietnamese/English 0/0; French 0/0; two-column proxy 36,59%/40%. Trang skew và nhiều cột hiện được đánh dấu `needs_review`; hybrid giữ cả native và OCR nhưng cần kiểm tra thứ tự. Những số này không đại diện cho sách thật. Browser smoke vẫn bị chặn bởi `browser access host is unavailable`.

Một lỗi citation thật được phát hiện trên canonical OCR đã tạo trước bản sửa: chunk cuối của sách thử 120 trang có locator trang 117 dù chứa nội dung đến trang 120; sách 300 trang tương tự trang 297/300. Code mới chia retrieval chunk và translation unit theo ranh giới trang/phương pháp trích xuất, đồng thời đưa hash cấu hình và artifact vào canonical version. Search, Chat và source-passage API hiện suy ra **khoảng trang** từ DocumentBlock cho các chunk cũ và không trình bày locator một trang sai; Reader hiển thị khoảng trang. Đây là giảm thiểu chỉ đọc, không phục hồi vị trí trang chính xác. Các Book đã READY trước bản sửa vẫn giữ nguyên dữ liệu, ID, bản dịch và vector; cần một quy trình version-aware riêng nếu muốn tái lập citation một trang chính xác.

Crash/restart synthetic 100 trang trên Dev: worker dừng sau checkpoint trang 50; worker mới OCR đúng trang 51–100, tái dùng artifact trang 1, fence token cũ, tạo 100 page record và 100 chunk với locator đầu/giữa/cuối 1/51/100, hoàn thành READY trong 194,57 giây. Ingestion worker local đã được khởi động lại. Migration 0008 vẫn chỉ ở Dev; `alembic current` và `alembic check` đã PASS. Không có migration Primary.

## Translation reliability — kiểm tra 2026-12-08

Branch `feature/translation-reliability-provider-handoff` thêm migrations 0009–0010 và Gemini-first job policy. Neon `folioryn-dev` đã áp dụng 0010 qua direct endpoint guard; `alembic check` không thấy drift. Neon Primary vẫn chưa áp dụng 0009–0010. Job Ollama lịch sử `b34abeb4-1816-44bf-953c-20502da75e44` vẫn failed `invalid_output`, provider `qwen2.5:3b`, 3 requests và 5.648 token reservation; không retry hoặc sửa job. Subtype invalid output lịch sử không thể xác định vì không lưu response/model diagnostic từ thời điểm lỗi.

Unit/mock tests xác nhận validation subtype, bounded Gemini retry, proposal sau 3 thất bại, owner/fencing/duplicate approval, decline, expired proposal, bảo toàn revision khi chuyển Gemini→Ollama và user budget. Synthetic local Ollama `qwen2.5:3b` trả structured output cho 1–2 unit; đây không phải bằng chứng chất lượng dịch. Backend regression cuối `134 passed, 3 skipped` với pytest temp riêng dưới workspace; focused reliability `15 passed`. Frontend typecheck/build pass. Neon Dev read-only sau migration xác nhận version `0010_translation_style`, ba bảng mới và job Ollama lịch sử không đổi. Phép thử Neon concurrency test-owned cuối cùng pass; hai lần trước bị race shared queue rồi test được giới hạn theo job ID. Không có Gemini live call. Giá `GEMINI_COST_RATE_MICROUSD_PER_MILLION` trên Dev chưa được xác nhận/cấu hình dương; job Gemini mới phải bị từ chối có kiểm soát cho đến khi admin xác minh giá và budget. UI chủ yếu hiển thị tiến độ, provider và lựa chọn fallback, không làm người dùng quản lý token/fencing/proposal ID.

Những thay đổi frontend landing/auth/library và `backend/app/routers/auth.py` hiện nằm trong working tree như công việc riêng của người dùng, không thuộc commit Translation Reliability. Chưa có browser E2E cho handoff, chưa có paid Gemini failover thật, và chưa thể tuyên bố chất lượng văn học hoặc public deployment.

## Nợ và việc tiếp theo

P0: xác nhận chat/citation và refresh trong browser với tài khoản dev; điều tra 422 nếu tái xuất; hoàn thiện kiểm thử E2E với sách thực do người dùng sở hữu. P1: title/author extraction có provenance, Reader mode original/translated/bilingual, đánh giá bản dịch tiếng Việt bằng con người. P2: long-book benchmark, public security hardening, monitoring và deployment gate. Phase D3 tạm hoãn.
