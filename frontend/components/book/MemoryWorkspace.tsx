"use client";

import { FormEvent, useMemo, useState } from "react";
import { api, json } from "@/lib/api";
import type { Character, Glossary, Proposal, TranslationJob } from "@/lib/types";
import { TARGET_LANGUAGE } from "@/components/book/bookHelpers";

type MemoryWorkspaceProps = {
  bookId: string;
  bookTitle?: string | null;
  bookAuthor?: string | null;
  chaptersCount?: number;
  glossary: Glossary[];
  characters: Character[];
  proposals: Proposal[];
  jobs: TranslationJob[];
  busy: boolean;
  error?: string | null;
  act: (action: () => Promise<unknown>) => Promise<void>;
  onReloadMemory: () => void;
};

type CategoryTab = "all" | "glossary" | "characters" | "proposals";

type EditTarget =
  | { kind: "glossary"; item: Glossary; translation: string; locked: boolean }
  | { kind: "character"; item: Character; factValue: string };

const FACT_KIND_LABELS: Record<string, string> = {
  pronoun: "Xưng hô",
  relationship: "Quan hệ",
  alias: "Biệt danh",
  address: "Cách gọi",
  attribute: "Thuộc tính",
};

function formatProposalSummary(item: Proposal): { title: string; detail: string } {
  const p = item.payload || {};
  const title =
    (typeof p.source_term === "string" && p.source_term) ||
    (typeof p.character_name === "string" && p.character_name) ||
    (typeof p.term === "string" && p.term) ||
    (item.kind === "glossary" ? "Đề xuất thuật ngữ" : "Đề xuất nhân vật");
  const detail =
    (typeof p.translation === "string" && p.translation) ||
    (typeof p.fact_value === "string" && p.fact_value) ||
    JSON.stringify(p);
  return { title, detail };
}

export default function MemoryWorkspace({
  bookId,
  bookTitle,
  bookAuthor,
  chaptersCount = 0,
  glossary,
  characters,
  proposals,
  jobs,
  busy,
  error,
  act,
  onReloadMemory,
}: MemoryWorkspaceProps) {
  const [activeTab, setActiveTab] = useState<CategoryTab>("all");
  const [search, setSearch] = useState("");

  // Add modal state
  const [addOpen, setAddOpen] = useState(false);
  const [addKind, setAddKind] = useState<"glossary" | "character">("glossary");
  const [term, setTerm] = useState("");
  const [translation, setTranslation] = useState("");
  const [locked, setLocked] = useState(true);
  const [name, setName] = useState("");
  const [factKind, setFactKind] = useState("pronoun");
  const [factKey, setFactKey] = useState("");
  const [factValue, setFactValue] = useState("");

  // Edit modal state
  const [editTarget, setEditTarget] = useState<EditTarget | null>(null);

  const lockedCount = useMemo(() => glossary.filter((g) => g.locked).length, [glossary]);
  const approvedCharCount = useMemo(
    () => characters.filter((c) => c.approval === "approved").length,
    [characters],
  );
  const pendingCount = useMemo(() => {
    const pCount = proposals.filter((p) => p.status === "suggested").length;
    const gCount = glossary.filter((g) => g.approval !== "approved").length;
    const cCount = characters.filter((c) => c.approval !== "approved").length;
    return pCount + gCount + cCount;
  }, [proposals, glossary, characters]);

  const query = search.trim().toLowerCase();

  const filteredGlossary = useMemo(() => {
    if (activeTab !== "all" && activeTab !== "glossary") return [];
    if (!query) return glossary;
    return glossary.filter(
      (item) =>
        item.source_term.toLowerCase().includes(query) ||
        item.translation.toLowerCase().includes(query),
    );
  }, [activeTab, glossary, query]);

  const filteredCharacters = useMemo(() => {
    if (activeTab !== "all" && activeTab !== "characters") return [];
    if (!query) return characters;
    return characters.filter(
      (item) =>
        item.character_name.toLowerCase().includes(query) ||
        item.fact_value.toLowerCase().includes(query) ||
        item.fact_key.toLowerCase().includes(query),
    );
  }, [activeTab, characters, query]);

  const filteredProposals = useMemo(() => {
    if (activeTab !== "all" && activeTab !== "proposals") return [];
    if (!query) return proposals;
    return proposals.filter((item) => {
      const summary = formatProposalSummary(item);
      return (
        summary.title.toLowerCase().includes(query) ||
        summary.detail.toLowerCase().includes(query) ||
        item.kind.toLowerCase().includes(query)
      );
    });
  }, [activeTab, proposals, query]);

  const totalVisible =
    filteredGlossary.length + filteredCharacters.length + filteredProposals.length;
  const totalAll = glossary.length + characters.length + proposals.length;

  async function handleAddSubmit(event: FormEvent) {
    event.preventDefault();
    if (addKind === "glossary") {
      await act(async () => {
        await api(
          `/translation/books/${bookId}/glossary`,
          json({
            source_term: term.trim(),
            translation: translation.trim(),
            target_language: TARGET_LANGUAGE,
            locked,
            approval: "approved",
            provenance: "user",
          }),
        );
        setTerm("");
        setTranslation("");
        setLocked(true);
        setAddOpen(false);
        onReloadMemory();
      });
    } else {
      await act(async () => {
        await api(
          `/translation/books/${bookId}/characters`,
          json({
            character_name: name.trim(),
            fact_kind: factKind,
            fact_key: (factKey || factKind).trim(),
            fact_value: factValue.trim(),
            approval: "approved",
            provenance: "user",
          }),
        );
        setName("");
        setFactKey("");
        setFactValue("");
        setAddOpen(false);
        onReloadMemory();
      });
    }
  }

  async function handleEditSubmit(event: FormEvent) {
    event.preventDefault();
    if (!editTarget) return;
    if (editTarget.kind === "glossary") {
      await act(async () => {
        await api(`/translation/books/${bookId}/glossary/${editTarget.item.id}`, {
          method: "PUT",
          body: JSON.stringify({
            translation: editTarget.translation.trim(),
            locked: editTarget.locked,
            approval: "approved",
            provenance: "user",
          }),
        });
        setEditTarget(null);
        onReloadMemory();
      });
    } else {
      await act(async () => {
        await api(`/translation/books/${bookId}/characters/${editTarget.item.id}`, {
          method: "PUT",
          body: JSON.stringify({
            fact_value: editTarget.factValue.trim(),
            valid_until: null,
            approval: "approved",
            provenance: "user",
          }),
        });
        setEditTarget(null);
        onReloadMemory();
      });
    }
  }

  return (
    <section className="mem-shell">
      <header className="mem-topbar">
        <div className="mem-topbar-title">
          <h1>Book Memory</h1>
          <span className="mem-subtitle">
            {bookTitle || "Sách hiện tại"}
            {bookAuthor ? ` · ${bookAuthor}` : ""}
          </span>
        </div>
        <button
          type="button"
          className="button"
          onClick={() => {
            setAddKind(activeTab === "characters" ? "character" : "glossary");
            setAddOpen(true);
          }}
        >
          + Thêm mục nhớ
        </button>
      </header>

      <div className="mem-content">
        {error && <p className="status error" role="alert">{error}</p>}
        {/* 3 Summary Metrics */}
        <div className="mem-metrics-grid" aria-label="Tổng quan bộ nhớ sách">
          <div className="mem-metric-card">
            <div className="mem-metric-head">
              <span>Thuật ngữ đã khóa</span>
              <span className="mem-pill is-success">
                <i className="mem-dot" aria-hidden="true" />
                Nhất quán
              </span>
            </div>
            <div className="mem-metric-val">
              <strong className="is-success">{lockedCount}</strong>
              <span>
                {chaptersCount > 0 ? `trên ${chaptersCount} chương` : `trong ${glossary.length} thuật ngữ`}
              </span>
            </div>
          </div>

          <div className="mem-metric-card">
            <div className="mem-metric-head">
              <span>Nhân vật &amp; quy tắc</span>
              <span className="mem-pill is-info">Nhân vật</span>
            </div>
            <div className="mem-metric-val">
              <strong>{characters.length}</strong>
              <span>
                {approvedCharCount} đã duyệt · {characters.length - approvedCharCount} gợi ý
              </span>
            </div>
          </div>

          <div className="mem-metric-card">
            <div className="mem-metric-head">
              <span>Chờ duyệt</span>
              <span className="mem-pill is-neutral">Cần kiểm tra</span>
            </div>
            <div className="mem-metric-val">
              <strong>{pendingCount}</strong>
              <span>từ đề xuất AI &amp; bản nháp</span>
            </div>
          </div>
        </div>

        {/* Filter & Search */}
        <div className="mem-controls">
          <div className="mem-tabs" role="tablist" aria-label="Nhóm bộ nhớ">
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "all"}
              className={`mem-tab ${activeTab === "all" ? "active" : ""}`}
              onClick={() => setActiveTab("all")}
            >
              Tất cả ({totalAll})
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "glossary"}
              className={`mem-tab ${activeTab === "glossary" ? "active" : ""}`}
              onClick={() => setActiveTab("glossary")}
            >
              Thuật ngữ ({glossary.length})
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "characters"}
              className={`mem-tab ${activeTab === "characters" ? "active" : ""}`}
              onClick={() => setActiveTab("characters")}
            >
              Nhân vật ({characters.length})
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "proposals"}
              className={`mem-tab ${activeTab === "proposals" ? "active" : ""}`}
              onClick={() => setActiveTab("proposals")}
            >
              Đề xuất AI ({proposals.length})
            </button>
          </div>

          <div className="mem-search-wrap">
            <input
              type="search"
              className="mem-search"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              placeholder="Lọc thuật ngữ, nhân vật hoặc bản dịch..."
              aria-label="Lọc bộ nhớ sách"
            />
          </div>
        </div>

        {/* Unified Table */}
        <div className="mem-table-wrap">
          {totalVisible === 0 ? (
            <div className="mem-empty">
              <p>
                {totalAll === 0
                  ? "Chưa có thuật ngữ, quy tắc nhân vật hay đề xuất nào cho cuốn sách này."
                  : "Không tìm thấy mục nào khớp với bộ lọc hiện tại."}
              </p>
              {totalAll === 0 && (
                <button
                  type="button"
                  className="button quiet"
                  onClick={() => {
                    setAddKind("glossary");
                    setAddOpen(true);
                  }}
                >
                  Thêm thuật ngữ đầu tiên
                </button>
              )}
            </div>
          ) : (
            <div className="mem-table-scroll">
              <table className="mem-table">
                <thead>
                  <tr>
                    <th>Thuật ngữ / Nhân vật</th>
                    <th>Bản dịch / Quy tắc tiếng Việt</th>
                    <th>Phân loại</th>
                    <th>Xuất hiện</th>
                    <th>Trạng thái</th>
                    <th className="is-right">Thao tác</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredGlossary.map((item) => (
                    <tr key={`g-${item.id}`}>
                      <td>
                        <strong className="mem-term">{item.source_term}</strong>
                      </td>
                      <td>
                        <span className="mem-reading">{item.translation}</span>
                      </td>
                      <td>
                        <span className="mem-pill is-neutral">Thuật ngữ</span>
                      </td>
                      <td className="mem-meta">
                        {item.known_from_chapter ? `Ch. ${item.known_from_chapter}` : "—"}
                      </td>
                      <td>
                        {item.locked ? (
                          <span className="mem-pill is-success">Đã khóa</span>
                        ) : item.approval === "approved" ? (
                          <span className="mem-pill is-success">Đã duyệt</span>
                        ) : (
                          <span className="mem-pill is-info">Chờ duyệt</span>
                        )}
                      </td>
                      <td className="is-right">
                        <button
                          type="button"
                          className="mem-action-btn"
                          disabled={busy}
                          onClick={() =>
                            setEditTarget({
                              kind: "glossary",
                              item,
                              translation: item.translation,
                              locked: item.locked,
                            })
                          }
                        >
                          Sửa
                        </button>
                      </td>
                    </tr>
                  ))}

                  {filteredCharacters.map((item) => (
                    <tr key={`c-${item.id}`}>
                      <td>
                        <strong className="mem-term">{item.character_name}</strong>
                      </td>
                      <td>
                        <span className="mem-reading">{item.fact_value}</span>
                        {item.fact_key && item.fact_key !== item.fact_kind && (
                          <span className="mem-subkey">{item.fact_key}</span>
                        )}
                      </td>
                      <td>
                        <span className="mem-pill is-neutral">
                          Nhân vật · {FACT_KIND_LABELS[item.fact_kind] || item.fact_kind}
                        </span>
                      </td>
                      <td className="mem-meta">
                        {item.known_from_chapter ? `Ch. ${item.known_from_chapter}` : "—"}
                      </td>
                      <td>
                        {item.approval === "approved" ? (
                          <span className="mem-pill is-success">Đã duyệt</span>
                        ) : (
                          <span className="mem-pill is-info">Chờ duyệt</span>
                        )}
                      </td>
                      <td className="is-right">
                        <button
                          type="button"
                          className="mem-action-btn"
                          disabled={busy}
                          onClick={() =>
                            setEditTarget({
                              kind: "character",
                              item,
                              factValue: item.fact_value,
                            })
                          }
                        >
                          Sửa
                        </button>
                      </td>
                    </tr>
                  ))}

                  {filteredProposals.map((item) => {
                    const summary = formatProposalSummary(item);
                    const canReview = item.status === "suggested" && Boolean(jobs[0]);
                    return (
                      <tr key={`p-${item.id}`}>
                        <td>
                          <strong className="mem-term">{summary.title}</strong>
                        </td>
                        <td>
                          <span className="mem-reading">{summary.detail}</span>
                        </td>
                        <td>
                          <span className="mem-pill is-neutral">
                            Đề xuất AI · {item.kind === "glossary" ? "Thuật ngữ" : "Nhân vật"}
                          </span>
                        </td>
                        <td className="mem-meta">—</td>
                        <td>
                          {item.status === "approved" ? (
                            <span className="mem-pill is-success">Đã duyệt</span>
                          ) : item.status === "suggested" ? (
                            <span className="mem-pill is-info">Chờ duyệt</span>
                          ) : (
                            <span className="mem-pill is-neutral">Đã từ chối</span>
                          )}
                        </td>
                        <td className="is-right">
                          {canReview ? (
                            <span className="mem-row-actions">
                              <button
                                type="button"
                                className="mem-action-btn"
                                disabled={busy}
                                onClick={() =>
                                  void act(async () => {
                                    await api(
                                      `/translation/jobs/${jobs[0].id}/proposals/${item.id}/review`,
                                      json({ decision: "approve", provenance: "user" }),
                                    );
                                    onReloadMemory();
                                  })
                                }
                              >
                                Duyệt
                              </button>
                              <button
                                type="button"
                                className="mem-action-btn is-muted"
                                disabled={busy}
                                onClick={() =>
                                  void act(async () => {
                                    await api(
                                      `/translation/jobs/${jobs[0].id}/proposals/${item.id}/review`,
                                      json({ decision: "reject", provenance: "user" }),
                                    );
                                    onReloadMemory();
                                  })
                                }
                              >
                                Từ chối
                              </button>
                            </span>
                          ) : (
                            <span className="mem-meta">Đã xử lý</span>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>

      {/* Add Modal */}
      {addOpen && (
        <div
          className="mem-modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-labelledby="mem-add-title"
          onClick={() => setAddOpen(false)}
        >
          <div className="mem-modal" onClick={(event) => event.stopPropagation()}>
            <div className="mem-modal-head">
              <h2 id="mem-add-title">Thêm vào Book Memory</h2>
              <button
                type="button"
                className="mem-modal-close"
                aria-label="Đóng"
                onClick={() => setAddOpen(false)}
              >
                ×
              </button>
            </div>

            <div className="mem-modal-switch" role="tablist">
              <button
                type="button"
                role="tab"
                aria-selected={addKind === "glossary"}
                className={`mem-tab ${addKind === "glossary" ? "active" : ""}`}
                onClick={() => setAddKind("glossary")}
              >
                Thuật ngữ (Glossary)
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={addKind === "character"}
                className={`mem-tab ${addKind === "character" ? "active" : ""}`}
                onClick={() => setAddKind("character")}
              >
                Quy tắc nhân vật
              </button>
            </div>

            <form onSubmit={handleAddSubmit} className="mem-modal-form">
              {addKind === "glossary" ? (
                <>
                  <div className="field">
                    <label htmlFor="mem-term">Thuật ngữ gốc</label>
                    <input
                      id="mem-term"
                      required
                      placeholder="Ví dụ: Alethiometer"
                      value={term}
                      onChange={(event) => setTerm(event.target.value)}
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="mem-translation">Bản dịch tiếng Việt</label>
                    <input
                      id="mem-translation"
                      required
                      placeholder="Ví dụ: Chân lý kế (Alethiometer)"
                      value={translation}
                      onChange={(event) => setTranslation(event.target.value)}
                    />
                  </div>
                  <label className="mem-check-row">
                    <input
                      type="checkbox"
                      checked={locked}
                      onChange={(event) => setLocked(event.target.checked)}
                    />
                    <span>Khóa thuật ngữ để AI luôn dịch nhất quán</span>
                  </label>
                </>
              ) : (
                <>
                  <div className="field">
                    <label htmlFor="mem-char-name">Tên nhân vật</label>
                    <input
                      id="mem-char-name"
                      required
                      placeholder="Ví dụ: Lord Asriel"
                      value={name}
                      onChange={(event) => setName(event.target.value)}
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="mem-fact-kind">Loại quy tắc</label>
                    <select
                      id="mem-fact-kind"
                      value={factKind}
                      onChange={(event) => setFactKind(event.target.value)}
                    >
                      {Object.entries(FACT_KIND_LABELS).map(([value, label]) => (
                        <option key={value} value={value}>
                          {label}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="field">
                    <label htmlFor="mem-fact-key">Ngữ cảnh / Đối tượng liên quan</label>
                    <input
                      id="mem-fact-key"
                      placeholder="Ví dụ: với Lyra (tùy chọn)"
                      value={factKey}
                      onChange={(event) => setFactKey(event.target.value)}
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="mem-fact-value">Quy tắc dịch</label>
                    <input
                      id="mem-fact-value"
                      required
                      placeholder="Ví dụ: Huân tước Asriel · xưng chú - cháu với Lyra"
                      value={factValue}
                      onChange={(event) => setFactValue(event.target.value)}
                    />
                  </div>
                </>
              )}

              <div className="mem-modal-actions">
                <button
                  type="button"
                  className="button quiet"
                  onClick={() => setAddOpen(false)}
                >
                  Hủy
                </button>
                <button type="submit" className="button" disabled={busy}>
                  {busy ? "Đang lưu..." : "Lưu mục nhớ"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Edit Modal */}
      {editTarget && (
        <div
          className="mem-modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-labelledby="mem-edit-title"
          onClick={() => setEditTarget(null)}
        >
          <div className="mem-modal" onClick={(event) => event.stopPropagation()}>
            <div className="mem-modal-head">
              <h2 id="mem-edit-title">
                {editTarget.kind === "glossary" ? "Sửa thuật ngữ" : "Sửa quy tắc nhân vật"}
              </h2>
              <button
                type="button"
                className="mem-modal-close"
                aria-label="Đóng"
                onClick={() => setEditTarget(null)}
              >
                ×
              </button>
            </div>

            <form onSubmit={handleEditSubmit} className="mem-modal-form">
              {editTarget.kind === "glossary" ? (
                <>
                  <div className="field">
                    <label>Thuật ngữ gốc</label>
                    <input value={editTarget.item.source_term} disabled />
                  </div>
                  <div className="field">
                    <label htmlFor="mem-edit-translation">Bản dịch tiếng Việt</label>
                    <input
                      id="mem-edit-translation"
                      required
                      value={editTarget.translation}
                      onChange={(event) =>
                        setEditTarget({ ...editTarget, translation: event.target.value })
                      }
                    />
                  </div>
                  <label className="mem-check-row">
                    <input
                      type="checkbox"
                      checked={editTarget.locked}
                      onChange={(event) =>
                        setEditTarget({ ...editTarget, locked: event.target.checked })
                      }
                    />
                    <span>Khóa thuật ngữ (Locked)</span>
                  </label>
                </>
              ) : (
                <>
                  <div className="field">
                    <label>Nhân vật</label>
                    <input value={editTarget.item.character_name} disabled />
                  </div>
                  <div className="field">
                    <label htmlFor="mem-edit-fact">Quy tắc tiếng Việt</label>
                    <input
                      id="mem-edit-fact"
                      required
                      value={editTarget.factValue}
                      onChange={(event) =>
                        setEditTarget({ ...editTarget, factValue: event.target.value })
                      }
                    />
                  </div>
                </>
              )}

              <div className="mem-modal-actions">
                <button
                  type="button"
                  className="button quiet"
                  onClick={() => setEditTarget(null)}
                >
                  Hủy
                </button>
                <button type="submit" className="button" disabled={busy}>
                  {busy ? "Đang lưu..." : "Cập nhật"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </section>
  );
}
