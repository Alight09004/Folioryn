# Quyết định và giả định

| Trạng thái | Quyết định | Lý do / hệ quả |
| --- | --- | --- |
| Đã xác nhận | Sản phẩm là thư viện riêng tư do người dùng upload; không seed/catalog | Owner phải đến từ auth server; legacy ownerless bị cách ly |
| Đã xác nhận | UX hiện chỉ dịch sang tiếng Việt khi người dùng bấm bắt đầu | Backend giữ `target_language="Vietnamese"` để tương thích revision cũ; Reader dùng đúng cùng identifier |
| Đã xác nhận | Dò nguồn từ normalized content bằng local detector, trả `und`/`mul` khi không đủ chứng cứ | Metadata khai báo được đối chiếu, không tự động coi là sự thật; không gọi LLM để dò ngôn ngữ |
| Đã xác nhận | D1.1 dùng Tesseract 5 + pypdfium2 theo trang, giữ pdfplumber cho text layer | OCR cục bộ chọn lọc, checkpoint theo trang, không gọi cloud; PDF bất định phải review và không gắn READY giả |
| Đã xác nhận cho D1.1 | Chỉ reprocess PDF chưa có canonical source; artifact trang bất biến và hash-verified | Tránh ghi đè source/translation/vector của sách đã đọc hoặc dịch; promotion version mới cần thiết kế riêng |
| Chưa quyết định | OCR cho CJK, scan lịch sử khó, review UI từng trang và sandbox OS | Pilot English/Vietnamese đơn giản không chứng minh chất lượng các nhóm này; giữ needs_review thay vì quảng bá hỗ trợ rộng |
| Đã xác nhận | PostgreSQL queue, worker riêng, local embeddings, Qdrant và private object storage | Tránh thêm Redis/Celery khi chưa có nhu cầu vận hành thực |
| Đã xác nhận 2026-12-08 | Job dịch mới ưu tiên Gemini; chỉ chuyển sang Ollama sau lỗi đủ điều kiện, retry hữu hạn và owner xác nhận | Job cũ giữ provider; không chuyển tự động; lưu provider segment và fence worker cũ; chi phí/request/token không reset khi đổi model |
| Đã xác nhận 2026-12-08 | Chỉ ghi diagnostic validation an toàn; raw prompt/source/model response không nằm trong attempt metadata | Điều tra được subtype lỗi mới nhưng không thể suy ngược subtype của job Ollama lịch sử |
| Đã xác nhận cho dev | Qdrant embedded đóng client sau mỗi thao tác có khóa, mở lại khi cần | API và worker không giữ khóa thư mục đồng thời; chưa kiểm thử tải cao, môi trường public cần Qdrant server riêng hoặc thiết kế truy cập khác |
| Chưa quyết định | Cơ chế sửa title/author và review provenance | Không suy đoán tên sách từ filename như metadata đáng tin |
| Chưa quyết định | Ngưỡng chất lượng dịch và corpus đánh giá thực | Automated terminology checks không chứng minh độ trung thành/ngữ điệu |
| Chưa quyết định | Hạ tầng public, bảo mật mở rộng và giới hạn chi phí | Cần phê duyệt trước Phase D3/deployment/Primary migration |

| Confirmed for development, 2026-12-08 | Separate authorial PDF sections from technical translation units and retrieval chunks | Use validated outline/TOC/visible-heading evidence, retain uncertain content and warnings, never call a 30k-character window an authorial chapter. |
| Confirmed for development, 2026-12-08 | Keep immutable source candidates and require explicit owner-authorized activation | No automatic Maurice promotion; preserve historic source, revisions and citations. Active search is version-filtered. |
| Confirmed for development, 2026-12-08 | Pin each new translation job to canonical source version as well as content hash | Two structures can share identical text hashes; migration 0013 backfills uniquely identifiable historical jobs and fences ambiguous ones. |
| Open | Quality threshold for promoting real reprocessed books and manual review UI | Synthetic and one real 56-page structure comparison do not prove general reading-order or paragraph fidelity. |

| Status | Decision | Rationale |
| --- | --- | --- |
| Confirmed for development, 2026-12-12 | Keep the native/Tesseract fast path and run Docling only on selected review pages in a separate runtime | The measured layout page cost exceeds routine native extraction; layout labels and geometry are useful evidence but cannot certify recognition accuracy. |
| Confirmed for development, 2026-12-12 | Keep Surya model weights out of the MIT-covered default installation | Code is Apache-2.0 but model weights carry modified OpenRAIL-M terms and were not benchmarked here. A disabled loopback adapter allows a separately licensed evaluation. |
| Confirmed for development, 2026-12-12 | Refuse both review continuation paths when source integrity remains unresolved | A human reason alone cannot repair missing narrative or an uncertain page; page corrections are immutable and tied to the exact artifact. |
| Open | Alice candidate activation, human ground truth, CJK, Docker sizing and browser review verification | Twelve chapter boundaries in a read-only replay do not prove complete prose or acceptable resource use. |
