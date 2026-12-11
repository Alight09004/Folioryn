"use client";

import { useEffect, useLayoutEffect, useState } from "react";

export type TourStep = {
  id: string;
  target?: string;
  eyebrow: string;
  title: string;
  description: string;
  tip?: string;
};

const TOUR_STEPS: TourStep[] = [
  {
    id: "welcome",
    eyebrow: "Chào mừng đến với Folioryn",
    title: "Quy trình đọc & dịch sách riêng tư",
    description:
      "Tài khoản mới bắt đầu với thư viện trống. Quy trình chuẩn gồm 4 bước: Tải sách lên → Chờ xử lý 100% → Theo dõi dịch & Bộ nhớ sách ở thanh bên → Đọc song ngữ và Hỏi AI có trích dẫn.",
    tip: "Mẹo: Bạn có thể mở lại hướng dẫn này bất kỳ lúc nào qua nút “Hướng dẫn sử dụng Folioryn” ở góc trên.",
  },
  {
    id: "upload",
    target: '[data-tour="upload-zone"]',
    eyebrow: "Bước 1 · Tải sách lên",
    title: "Chọn tệp TXT, EPUB, PDF hoặc DOCX (≤ 25 MB)",
    description:
      "Sau khi chọn tệp và bấm “Tải lên”, hệ thống tự động tách chương, nhận diện ngôn ngữ nguồn và chạy OCR nếu là PDF scan. Khi thẻ sách báo “Sẵn sàng 100%”, sách sẽ xuất hiện trong mục “Mở gần đây” ở thanh bên.",
    tip: "Tiếp theo, hãy bấm vào tên sách trên kệ hoặc trong “Mở gần đây” để mở thanh công cụ bên trái.",
  },
  {
    id: "sidebar",
    target: '[data-tour="sidebar"]',
    eyebrow: "Bước 2 · Sau khi tải lên, vào mục nào trên Sidebar?",
    title: "5 không gian trong mục “Sách đang mở”",
    description:
      "• Dịch thuật: Xem tiến trình dịch tự động sang tiếng Việt theo từng chương.\n• Bộ nhớ sách: Duyệt tên nhân vật, xưng hô và thuật ngữ khóa.\n• Đọc sách: Đọc song ngữ đối chiếu, tô sáng & gạch chân.\n• Tìm trong sách & Hỏi AI: Tra cứu đoạn gốc và hỏi AI kèm trích dẫn trang.",
    tip: "Dùng “Tìm kiếm nhanh (⌘K)” ở đầu thanh bên để chuyển nhanh giữa các sách và mục.",
  },
  {
    id: "library",
    target: '[data-tour="topbar-actions"]',
    eyebrow: "Bước 3 · Quản lý kệ sách",
    title: "Sửa thông tin, ảnh bìa & cài đặt cá nhân",
    description:
      "Ở mỗi thẻ sách trên kệ, bấm nút ba chấm (…) để sửa tên sách, tác giả, tải ảnh bìa riêng hoặc xóa sách. Bấm vào avatar ở góc dưới cùng thanh bên để mở “Cài đặt” mặc định hoặc “Đăng xuất”.",
  },
];

type Rect = { top: number; left: number; width: number; height: number };

export default function LibraryGuideTour({
  open,
  onClose,
  onFinish,
}: {
  open: boolean;
  onClose: () => void;
  onFinish: () => void;
}) {
  const [stepIndex, setStepIndex] = useState(0);
  const [targetRect, setTargetRect] = useState<Rect | null>(null);
  const [viewport, setViewport] = useState({ width: 1280, height: 800 });

  useEffect(() => {
    if (open) setStepIndex(0);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") onClose();
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  const step = TOUR_STEPS[stepIndex];

  useLayoutEffect(() => {
    if (!open) return;

    function measure() {
      setViewport({ width: window.innerWidth, height: window.innerHeight });
      if (!step.target) {
        setTargetRect(null);
        return;
      }
      const el = document.querySelector(step.target) as HTMLElement | null;
      if (!el) {
        setTargetRect(null);
        return;
      }
      const rect = el.getBoundingClientRect();
      if (rect.width === 0 || rect.height === 0) {
        setTargetRect(null);
        return;
      }
      setTargetRect({
        top: rect.top,
        left: rect.left,
        width: rect.width,
        height: rect.height,
      });
    }

    if (step.target) {
      const el = document.querySelector(step.target) as HTMLElement | null;
      el?.scrollIntoView({ behavior: "smooth", block: "nearest", inline: "nearest" });
    }
    measure();
    const timer = setTimeout(measure, 180);
    window.addEventListener("resize", measure);
    window.addEventListener("scroll", measure, true);
    return () => {
      clearTimeout(timer);
      window.removeEventListener("resize", measure);
      window.removeEventListener("scroll", measure, true);
    };
  }, [open, stepIndex, step.target]);

  if (!open) return null;

  const isFirst = stepIndex === 0;
  const isLast = stepIndex === TOUR_STEPS.length - 1;

  // Compute safe popover position near targetRect, or centered when no targetRect
  const cardWidth = Math.min(400, viewport.width - 32);
  let cardStyle: React.CSSProperties;
  if (!targetRect) {
    cardStyle = {
      top: "50%",
      left: "50%",
      transform: "translate(-50%, -50%)",
      width: cardWidth,
    };
  } else {
    const pad = 16;
    const estHeight = 250;
    const spaceRight = viewport.width - (targetRect.left + targetRect.width);
    const spaceBelow = viewport.height - (targetRect.top + targetRect.height);

    let left: number;
    let top: number;
    if (spaceRight >= cardWidth + pad * 2) {
      left = targetRect.left + targetRect.width + pad;
      top = Math.max(pad, Math.min(targetRect.top, viewport.height - estHeight - pad));
    } else if (spaceBelow >= estHeight + pad) {
      left = Math.max(pad, Math.min(targetRect.left, viewport.width - cardWidth - pad));
      top = targetRect.top + targetRect.height + pad;
    } else {
      left = Math.max(pad, Math.min(targetRect.left, viewport.width - cardWidth - pad));
      top = Math.max(pad, targetRect.top - estHeight - pad);
    }
    cardStyle = { top, left, width: cardWidth };
  }

  return (
    <div className="tour-layer" role="dialog" aria-modal="true" aria-labelledby="tour-step-title">
      {targetRect ? (
        <>
          <div className="tour-backdrop-click" onClick={onClose} aria-hidden="true" />
          <div
            className="tour-spotlight"
            aria-hidden="true"
            style={{
              top: Math.max(4, targetRect.top - 6),
              left: Math.max(4, targetRect.left - 6),
              width: targetRect.width + 12,
              height: targetRect.height + 12,
            }}
          />
        </>
      ) : (
        <div className="tour-backdrop-dim" onClick={onClose} aria-hidden="true" />
      )}

      <div className="tour-card" style={cardStyle}>
        <div className="tour-card-head">
          <span className="tour-eyebrow">{step.eyebrow}</span>
          <button type="button" className="lib-icon-btn" aria-label="Đóng hướng dẫn" onClick={onClose}>
            ✕
          </button>
        </div>
        <h2 id="tour-step-title" className="tour-title">
          {step.title}
        </h2>
        <p className="tour-desc">{step.description}</p>
        {step.tip && <p className="tour-tip">{step.tip}</p>}

        <div className="tour-foot">
          <div className="tour-dots" aria-label={`Bước ${stepIndex + 1} trên ${TOUR_STEPS.length}`}>
            {TOUR_STEPS.map((item, idx) => (
              <span key={item.id} className={`tour-dot${idx === stepIndex ? " is-active" : ""}`} />
            ))}
          </div>
          <div className="tour-actions">
            {!isFirst ? (
              <button type="button" className="button quiet compact" onClick={() => setStepIndex(i => i - 1)}>
                Quay lại
              </button>
            ) : (
              <button type="button" className="button quiet compact" onClick={onClose}>
                Bỏ qua
              </button>
            )}
            {isLast ? (
              <button type="button" className="button compact" onClick={onFinish}>
                Bắt đầu ngay
              </button>
            ) : (
              <button type="button" className="button compact" onClick={() => setStepIndex(i => i + 1)}>
                Tiếp theo
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
