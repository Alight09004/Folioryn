export function ingestionWarningLabel(code: string): string {
  const page = code.match(/_page:(\d+)$/)?.[1];
  const location = page ? ` (trang ${page})` : "";
  const key = code.replace(/_page:\d+$/, "");
  const grouped: Record<string, string> = {
    blank: "Trang trống đã được nhận diện",
    illustration: "Trang minh họa đã được nhận diện",
    decorative_or_small_image: "Ảnh trang trí hoặc ảnh nhỏ",
    paragraph_geometry_unverified: "Ranh giới đoạn văn cần kiểm tra thêm",
    duplicate_ocr_region_recovered: "Vùng chữ nhận dạng trùng đã được gộp",
    overlapping_text_recovered: "Hai lớp chữ trùng đã được đối chiếu",
    overlapping_text_candidate_selected: "Một lớp chữ được chọn tạm thời; cần đối chiếu trang scan",
    layout_agreement_recovered: "Bố cục và chữ đã được đối chiếu",
    page_extraction_unresolved: "Nội dung trang chưa được xác minh",
    semantic_chapters_unverified: "Ranh giới chương chưa được xác minh",
    cover_ocr_requires_source_review: "Chữ trên bìa cần đối chiếu nếu sử dụng",
  };
  if (grouped[key]) return `${grouped[key]}${location}.`;
  if (code.startsWith("skewed_scan_review_page:")) return `Trang quét bị nghiêng; cần kiểm tra chữ và thứ tự đọc${location}.`;
  if (code.startsWith("multi_column_scan_review_page:")) return `Bố cục nhiều cột cần kiểm tra thứ tự đọc${location}.`;
  if (code.startsWith("hybrid_reading_order_review_page:")) return `Chữ trong ảnh và chữ gốc cần đối chiếu thứ tự${location}.`;
  if (code.startsWith("overlapping_text_layers_page:")) return `Hai lớp chữ có thể trùng hoặc sai lệch${location}.`;
  if (code.startsWith("low_ocr_confidence_page:")) return `Chữ nhận dạng chưa đủ tin cậy${location}.`;
  if (code.startsWith("unverified_image_page:")) return `Ảnh có thể chứa chữ chưa nhận dạng được${location}.`;
  if (code.startsWith("unreliable_text_layer_page:")) return `Lớp chữ gốc có dấu hiệu lỗi${location}.`;
  if (code === "source_language_insufficient_text") return "Chưa đủ chữ để xác định ngôn ngữ nguồn.";
  if (code === "source_language_low_confidence") return "Chưa thể xác định chắc chắn ngôn ngữ nguồn.";
  if (code === "source_language_mixed") return "Sách có thể chứa nhiều ngôn ngữ.";
  return `Có cảnh báo trích xuất${location}; hãy kiểm tra bản gốc.`;
}
