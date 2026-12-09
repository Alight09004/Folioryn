import Link from "next/link";
import BrandMark from "@/components/BrandMark";
import LakesideCanvas from "@/components/LakesideCanvas";
import OpenWorkspaceButton from "@/components/OpenWorkspaceButton";

const PREVIEW_COVER_URL =
  "https://lh3.googleusercontent.com/aida/ALJJyrCplsxB2ju5HvxbRzer4GWfEbq290P2q5Y2AGLzR7T_mYs3qrw1GSQsyBW-DKqiNZ-4s5s077vrdbhO7lWBzmGLxpCHvVx3cdNpwex8vURnwCX6rYq5SSZ6Kdkg16IZeU4ApCv9gVCzzWVOHqXnpvtPAkcnjZ2x4dBmlaKsh3XQj9-v2WYX_MVdG4OGjCl7ikskugee4-TMuQneaKNXLuudNnvCT_Gn1Bes55qmbI2Ua5wC7o9abyGYNqqM6cLS";

export default function Landing() {
  return (
    <div className="landing-page">
      <div className="hero-stage">
        <LakesideCanvas variant="hero" />

        <div className="landing-header-shell">
          <header className="landing-header-float">
            <BrandMark href="/" />

            <nav className="topnav" aria-label="Điều hướng chính">
              <a href="#workflow">Quy trình đọc</a>
              <a href="#capabilities">Tính năng cốt lõi</a>
              <a href="#formats">Định dạng hỗ trợ</a>
            </nav>

            <div className="header-actions">
              <Link className="button secondary compact" href="/login">
                Đăng nhập
              </Link>
              <Link className="button compact" href="/login?mode=register">
                Tạo tài khoản
              </Link>
            </div>
          </header>
        </div>

        <section className="landing-shell landing-hero">
          <div className="hero-copy hero-glass">
            <span className="hero-badge">Không gian đọc &amp; tri thức cho độc giả Việt</span>
            <h1 className="hero-title">
              Đọc hiểu sách ngoại văn bằng Tiếng Việt, nhất quán từ chương đầu đến trang cuối.
            </h1>
            <p className="hero-lead">
              Tải sách lên, hệ thống tự động nhận diện ngôn ngữ gốc, dịch sang Tiếng Việt theo ngữ cảnh nhân vật và cho phép bạn hỏi đáp trực tiếp kèm trích dẫn kiểm chứng được.
            </p>
            <div className="hero-actions">
              <OpenWorkspaceButton className="button">
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                  <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
                  <polyline points="14 2 14 8 20 8" />
                  <line x1="12" y1="18" x2="12" y2="12" />
                  <polyline points="9 15 12 12 15 15" />
                </svg>
                <span>Mở không gian đọc</span>
              </OpenWorkspaceButton>
              <a className="button secondary" href="#workflow">
                Xem cách hoạt động
              </a>
            </div>
            <p className="hero-meta">Hỗ trợ PDF, EPUB, TXT, DOCX · Tự động nhận diện ngôn ngữ</p>
          </div>

          <div className="preview-card preview-glass" aria-label="Xem trước giao diện đọc song ngữ">
            <div className="preview-head">
              <div className="preview-book">
                <img
                  src={PREVIEW_COVER_URL}
                  alt="The Golden Compass"
                  className="preview-cover"
                  referrerPolicy="no-referrer"
                />
                <span className="preview-book-title">The Golden Compass · Chương 11</span>
              </div>
              <span className="preview-pill">Song ngữ Anh – Việt</span>
            </div>

            <div className="preview-body">
              <div className="preview-col">
                <span className="preview-lang">English · Original</span>
                <p className="preview-reading">
                  She let her mind settle into that curious stillness she had discovered, and the symbols began to speak.
                </p>
              </div>
              <div className="preview-col preview-col-vi">
                <span className="preview-lang preview-lang-vi">Tiếng Việt · Đã dịch</span>
                <p className="preview-reading">
                  Cô bé để tâm trí lắng xuống trong trạng thái tĩnh lặng kỳ lạ mà mình vừa khám phá, và các biểu tượng bắt đầu lên tiếng.
                </p>
              </div>
            </div>

            <div className="preview-foot">
              <div className="preview-answer">
                <span className="preview-mark" aria-hidden="true">F</span>
                <p className="preview-answer-text">
                  Lyra đọc chiếc alethiometer bằng trực giác tĩnh tâm thay vì tra sách giải mã.
                </p>
              </div>
              <span className="preview-pill">Ch. 11 · p. 192</span>
            </div>
          </div>
        </section>
      </div>

      <main className="landing-main">

        <section id="workflow" className="workflow-section">
          <div className="landing-shell">
            <div className="workflow-head">
              <h2>Quy trình đọc sách có hệ thống</h2>
              <p>Loại bỏ cấu hình ngôn ngữ thủ công, giữ trọn mạch đọc và tri thức trong một nơi.</p>
            </div>

            <div className="workflow-grid">
              <article className="workflow-card">
                <span className="workflow-icon primary" aria-hidden="true">
                  <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                    <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
                    <polyline points="14 2 14 8 20 8" />
                    <line x1="12" y1="18" x2="12" y2="12" />
                    <polyline points="9 15 12 12 15 15" />
                  </svg>
                </span>
                <h3>1. Tải sách &amp; tự nhận diện</h3>
                <p>
                  Đưa tệp PDF, EPUB, TXT hoặc DOCX vào thư viện. Hệ thống tự động phát hiện ngôn ngữ gốc và chia mục lục theo chương.
                </p>
              </article>

              <article className="workflow-card">
                <span className="workflow-icon success" aria-hidden="true">
                  <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                    <path d="m5 8 6 6" />
                    <path d="m4 14 6-6 2-3" />
                    <path d="M2 5h12" />
                    <path d="M7 2h1" />
                    <path d="m22 22-5-10-5 10" />
                    <path d="M14 18h6" />
                  </svg>
                </span>
                <h3>2. Dịch &amp; lưu Book Memory</h3>
                <p>
                  Dịch sang Tiếng Việt theo từng chương, đồng bộ tên nhân vật, đại từ xưng hô và thuật ngữ chuyên ngành xuyên suốt tác phẩm.
                </p>
              </article>

              <article className="workflow-card">
                <span className="workflow-icon subtle" aria-hidden="true">
                  <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                    <path d="M2 3h6a4 4 0 0 1 4 4v14a3 3 0 0 0-3-3H2z" />
                    <path d="M22 3h-6a4 4 0 0 0-4 4v14a3 3 0 0 1 3-3h7z" />
                  </svg>
                </span>
                <h3>3. Đọc song ngữ &amp; hỏi AI</h3>
                <p>
                  Chuyển đổi linh hoạt giữa nguyên bản, Tiếng Việt hoặc đối chiếu song song. Mọi câu trả lời AI đều dẫn thẳng về đúng đoạn văn gốc.
                </p>
              </article>
            </div>
          </div>
        </section>

        <section id="capabilities" className="cap-section">
          <div className="landing-shell cap-grid">
            <div className="cap-copy">
              <h2>Thiết kế cho những giờ đọc dài</h2>
              <p>
                Bề mặt giấy trung tính, phông chữ Noto Serif tối ưu cho dấu Tiếng Việt, chế độ Sáng / Sepia / Tối và thanh bên có thể thu gọn giúp bạn tập trung hoàn toàn vào văn bản.
              </p>
            </div>
            <div id="formats" className="formats-card">
              <h3>Định dạng &amp; quyền riêng tư</h3>
              <ul className="formats-list">
                <li>• Hỗ trợ nhập trực tiếp EPUB, PDF, DOCX và TXT.</li>
                <li>• Thư viện cá nhân và lịch sử hội thoại được lưu trữ riêng tư.</li>
                <li>• Luôn hiển thị rõ tiến độ xử lý từng chương, tạm dừng hoặc thử lại bất cứ lúc nào.</li>
              </ul>
            </div>
          </div>
        </section>
      </main>

      <footer className="landing-footer">
        <div className="landing-shell landing-footer-inner">
          <span className="landing-footer-copy">© 2026 Folioryn · Không gian đọc &amp; tri thức song ngữ</span>
          <div className="landing-footer-links">
            <Link href="/login">Đăng nhập</Link>
            <Link href="/login?mode=register">Đăng ký</Link>
            <Link href="/library">Thư viện cá nhân</Link>
          </div>
        </div>
      </footer>
    </div>
  );
}
