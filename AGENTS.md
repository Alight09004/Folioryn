# Folioryn — quy tắc làm việc lâu dài

Đọc [tầm nhìn](docs/PRODUCT_VISION.md), [yêu cầu](docs/PRODUCT_REQUIREMENTS.md), [kiến trúc](docs/ARCHITECTURE.md), [trạng thái kiểm chứng](docs/PROJECT_STATE.md) và [quyết định](docs/DECISIONS.md) trước khi thay đổi sản phẩm. `report.txt` giữ các báo cáo lịch sử; code và phép kiểm thử hiện tại quyết định trạng thái thực tế. Cập nhật tài liệu tương ứng khi contract, kiến trúc hoặc kết quả xác minh thay đổi.

Khi làm việc với OCR hoặc PDF, đọc thêm [D1.1 OCR setup và quality gates](docs/OCR_SETUP.md). Không suy rộng pilot OCR synthetic thành cam kết chất lượng sách scan dài hoặc ngôn ngữ chưa kiểm thử.

- Folioryn là workspace sách **riêng tư** cho người Việt. Mỗi tài khoản mới có thư viện trống; không có catalog hay sách được seed. Trải nghiệm hiện tại tự nhận diện ngôn ngữ nguồn và dịch chủ động sang tiếng Việt; backend có thể giữ contract đa ngôn ngữ.
- Ưu tiên đọc sách, bản dịch có căn cứ và citation đúng nguồn. Không trình bày suy luận AI như sự kiện đã được tác giả viết; memory gợi ý không có quyền của memory đã được duyệt.
- Kiểm tra Git status và file chủ sở hữu trước khi sửa. Giữ mọi staged/unstaged/untracked/ignored work. Không reset, stash, xóa dữ liệu, commit, push, merge hoặc deploy nếu chưa được yêu cầu.
- Không ghi Neon Primary, R2/Qdrant production, không gọi Gemini có phí khi chưa được cho phép. Dev phải kiểm tra endpoint/branch và storage/vector isolation trước mọi phép thử có ghi. Không in secrets hoặc URL có credentials.
- Không bypass migration guard, auth, ownership hoặc giới hạn tài nguyên. Migration mới phải additive sau 0007; không sửa migration đã áp dụng. Dùng worker độc lập cho ingestion và translation.
- Khi sửa frontend, đọc `frontend/AGENTS.md` và TasteSkill nếu có. Giữ thiết kế editorial, Reader dễ đọc và trạng thái dễ hiểu; không lộ raw enum, HTTP code hay thông số pipeline không cần thiết.
- Chứng minh bằng tests và luồng thực tế. Phân biệt unit/mock, isolated integration, browser smoke và quality review của con người. Ghi rõ phần chưa kiểm chứng; không tuyên bố OCR, long-book hoặc public deployment đã sẵn sàng.
