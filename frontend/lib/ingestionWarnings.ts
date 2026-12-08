export function ingestionWarningLabel(code: string): string {
  const page = code.match(/_page:(\d+)$/)?.[1];
  const location = page ? ` (trang ${page})` : "";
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
