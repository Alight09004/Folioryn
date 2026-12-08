# Yêu cầu đã xác nhận

1. **Workspace riêng tư:** người dùng mới thấy thư viện trống. Owner lấy từ session server, không từ request body. Mọi book, object, vector, chapter, unit, revision, memory, job, citation và conversation phải kiểm tra owner, kể cả khi truy cập bằng ID trực tiếp. Legacy ownerless bị cách ly.
2. **Ingestion:** TXT UTF-8/BOM UTF-16, EPUB reflowable, PDF có text hoặc scan được nhận dạng cục bộ khi đủ tin cậy, DOCX. Giữ bản gốc riêng tư; trích xuất theo thứ tự đọc, bảo toàn source anchors và số trang PDF; báo OCR required, needs review và incomplete thay vì READY giả. PDF lai hoặc text layer đáng ngờ phải xét theo trang/vùng, không bỏ qua chữ trong ảnh. Nhận diện ngôn ngữ từ text với kết quả không chắc chắn/mixed rõ ràng. Metadata title/author chỉ tự lấy khi có bằng chứng, cho phép sửa về sau.
3. **Dịch:** người dùng chủ động bắt đầu. UI hiện tại cố định tiếng Việt và không hỏi source/target language. Không tạo job dư nếu nguồn được xác định là tiếng Việt. Lưu unit/revision/checkpoint, provider/model, memory dependency; human-approved translation được bảo toàn. Job có budget, pause/resume/retry/cancel và worker recovery.
4. **Reader:** original, tiếng Việt và song ngữ; căn theo `SourceUnit.id`; điều hướng chương/đoạn, trạng thái đang dịch và lỗi, responsive/keyboard. Reader là giao diện đọc, không phải màn hình giám sát kỹ thuật.
5. **Book intelligence:** search và chat có kiểm tra owner, trích dẫn source unit/chapter hợp lệ và đường dẫn đến đúng đoạn nguồn. Khi không đủ bằng chứng thì từ chối suy diễn; không bịa citation. Memory gợi ý cần phê duyệt trước khi thành quy tắc chính thức.

## Cổng nghiệm thu

Kiểm thử hai tài khoản và ownerless vectors; upload → ingestion → nhận diện → index → job Ollama → revision → Reader → search → chat/citation → refresh. Ghi riêng bằng chứng từ unit mock, Neon Dev/local store/Qdrant, browser và đánh giá chất lượng thủ công. Không dùng bộ test tự động làm bằng chứng cho chất lượng văn học hoặc tài liệu hàng nghìn trang.
