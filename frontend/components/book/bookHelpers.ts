import type { SearchHit, TranslationJob } from "@/lib/types";

export const TARGET_LANGUAGE = "Vietnamese"; // Existing backend and revision identifier.

export type ChatMessage = {
  id?: string;
  role: string;
  content: string;
  citations?: SearchHit[];
  status?: string;
  grounding_level?: "verified" | "evidence_linked" | "partial" | "insufficient";
  locator_verified?: boolean;
  claim_supported?: boolean | null;
};

export const sourceLocation = (locator: Record<string, unknown> | null | undefined): string => {
  if (!locator) return "Đoạn gốc";
  if (typeof locator.page_start === "number" && typeof locator.page_end === "number") {
    return `Trang ${locator.page_start}–${locator.page_end}`;
  }
  if (typeof locator.page === "number") return `Trang ${locator.page}`;
  return "Đoạn gốc";
};

export const chapterRole = (role: string | undefined): string =>
  ({
    cover: "Bìa",
    contents: "Mục lục",
    front_matter: "Phần đầu sách",
    back_matter: "Phần cuối sách",
    appendix: "Phụ lục",
  }[role || ""] || "");

export const ingestionStageName = (stage: string): string =>
  ({
    upload: "Đang tải lên",
    parse: "Đang trích xuất và nhận dạng chữ",
    index: "Đang chuẩn bị tìm kiếm",
    verify: "Đang kiểm tra nội dung",
    complete: "Đã xử lý xong",
  }[stage] || "Đang xử lý");

export const languageName = (code: string | null | undefined): string =>
  ({
    en: "English",
    fr: "Français",
    ja: "日本語 (Tiếng Nhật)",
    ko: "한국어 (Tiếng Hàn)",
    zh: "中文 (Tiếng Trung)",
    "zh-cn": "简体中文 (Trung Giản thể)",
    "zh-tw": "繁體中文 (Trung Phồn thể)",
    vi: "Tiếng Việt",
    mul: "Nhiều ngôn ngữ",
    und: "Chưa xác định",
  }[(code || "und").toLowerCase()] || code || "Chưa xác định");

export const bcp47Lang = (code: string | null | undefined): string | undefined => {
  const norm = (code || "").trim().toLowerCase();
  if (!norm || norm === "und" || norm === "mul") return undefined;
  if (norm === "zh-cn" || norm === "zh-hans") return "zh-Hans";
  if (norm === "zh-tw" || norm === "zh-hant") return "zh-Hant";
  return norm;
};

export const statusName = (status: string): string =>
  ({
    ready: "Sẵn sàng đọc",
    complete: "Trích xuất xong",
    processing: "Đang xử lý",
    indexing: "Đang lập chỉ mục",
    failed: "Xử lý thất bại",
    needs_review: "Cần kiểm tra nội dung",
    ocr_required: "Cần nhận dạng chữ",
    incomplete: "Nội dung chưa đầy đủ",
    queued: "Đang chờ",
    running: "Đang dịch",
    completed: "Đã dịch xong",
    paused: "Đã tạm dừng",
    waiting_retry: "Đang chờ thử lại",
    canceled: "Đã hủy",
    budget_exhausted: "Đã hết hạn mức",
  }[status] || "Cần kiểm tra trạng thái");

export function translationFallbackNotice(job: TranslationJob): string | null {
  const switchedToOllama =
    job.provider === "ollama" &&
    Boolean(job.provider_history?.some((seg) => seg.provider === "gemini"));
  if (!switchedToOllama) return null;
  const ollamaSeg = [...(job.provider_history || [])]
    .reverse()
    .find((seg) => seg.provider === "ollama");
  const reason = job.error_code || (ollamaSeg as { reason?: string } | undefined)?.reason || "";
  const reasonText =
    ({
      rate_limit: "Gemini đang giới hạn tốc độ yêu cầu",
      quota_exhausted: "Gemini đã hết hạn mức hiện tại",
      provider_unavailable: "Gemini tạm thời không phản hồi (lỗi dịch vụ)",
      timeout_or_connection: "Kết nối tới Gemini bị gián đoạn",
      provider_rejected: "Mô hình Gemini hiện không khả dụng hoặc từ chối yêu cầu",
    } as Record<string, string>)[reason] || "Gemini gặp sự cố tạm thời";
  if (job.status === "completed") {
    return `${reasonText}, nên hệ thống đã tự động chuyển sang Ollama (${job.model}) và dịch hoàn tất.`;
  }
  return `${reasonText}, nên hệ thống đã tự động chuyển sang Ollama (${job.model}) để tiếp tục dịch.`;
}

export function translationErrorLabel(job: TranslationJob): string {
  const detail = job.error_detail;
  if (detail === "locked_term_missing" || job.error_code === "locked_term_missing") {
    return "Bản dịch chưa tuân thủ thuật ngữ đã duyệt. Cần kiểm tra trước khi tiếp tục.";
  }
  if (detail === "suspicious_length") {
    return "Một đoạn dịch có vẻ quá ngắn hoặc quá dài so với nguyên tác. Hệ thống chưa chấp nhận đoạn này.";
  }
  if (job.error_code === "invalid_output") {
    if (detail === "invalid_json" || detail === "schema_mismatch") {
      return "Mô hình trả bản dịch sai định dạng. Hệ thống đã thử với đoạn ngắn hơn nhưng chưa thành công.";
    }
    if (["missing_unit_ids", "unexpected_unit_ids", "duplicate_unit_ids", "wrong_unit_order"].includes(detail || "")) {
      return "Các đoạn dịch không khớp đoạn gốc nên chưa được lưu.";
    }
    if (detail === "empty_translation") {
      return "Mô hình chưa trả đủ nội dung dịch; đoạn gốc vẫn được giữ nguyên.";
    }
    return "Bản dịch trả về chưa hợp lệ. Chưa có đoạn nào sai được lưu.";
  }
  if (job.error_code === "rate_limit") return "Dịch vụ đang giới hạn yêu cầu. Hệ thống sẽ chờ trước khi thử lại.";
  if (job.error_code === "quota_exhausted") {
    return "Gemini đã hết hạn mức hiện tại. Bạn có thể chờ hoặc chuyển sang Ollama khi được đề nghị.";
  }
  if (job.error_code === "context_window") {
    return "Đoạn này vượt khả năng xử lý của mô hình hiện tại. Cần chia nhỏ nội dung hoặc thay cấu hình.";
  }
  if (job.error_code === "retry_limit") {
    return "Đã thử lại nhiều lần nhưng đoạn dịch vẫn chưa hợp lệ. Hãy kiểm tra mô hình trước khi thử tiếp.";
  }
  if (job.error_code === "provider_unavailable" || job.error_code === "timeout_or_connection") {
    return "Dịch vụ dịch tạm thời không phản hồi. Tiến trình đã lưu vẫn an toàn.";
  }
  if (job.error_code === "budget_exhausted" || job.error_code === "user_budget_exhausted") {
    return "Đã đạt giới hạn sử dụng. Không thể tự động tiếp tục.";
  }
  if (job.error_code === "provider_auth") {
    return "Dịch vụ dịch chưa được cấu hình hợp lệ. Vui lòng liên hệ người quản trị.";
  }
  if (job.error_code === "source_changed" || job.error_code === "job_configuration") {
    return "Nội dung hoặc cấu hình dịch cần được kiểm tra trước khi tiếp tục.";
  }
  return "Bản dịch chưa thể tiếp tục. Các đoạn đã hoàn thành vẫn được lưu.";
}

export function coverTone(code: string | null | undefined): "sepia" | "blue" | "elevated" {
  if (code === "en" || code === "fr") return "sepia";
  if (code === "vi" || code === "mul") return "blue";
  return "elevated";
}

export function citationLabel(hit: SearchHit, index: number): string {
  const loc = hit.source_locator;
  if (loc && typeof loc.page_start === "number" && typeof loc.page_end === "number") {
    return loc.page_start === loc.page_end ? `Trang ${loc.page_start}` : `Trang ${loc.page_start}–${loc.page_end}`;
  }
  if (loc && typeof loc.page === "number") return `Trang ${loc.page}`;
  return `Nguồn ${index + 1}`;
}

export function citationDistinctLabel(hit: SearchHit, index: number, allHits: SearchHit[]): string {
  const base = citationLabel(hit, index);
  const sameCount = allHits.filter((item, idx) => citationLabel(item, idx) === base).length;
  if (sameCount <= 1) return base;
  const occurrence = allHits.slice(0, index + 1).filter((item, idx) => citationLabel(item, idx) === base).length;
  return `${base} · Đoạn ${occurrence}`;
}
