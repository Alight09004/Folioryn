import { test, expect } from "@playwright/test";

test("citation opens the exact source passage without claiming semantic verification", async ({ page }) => {
  const bookId = "rag-browser-test-book";
  const chapterId = "rag-browser-test-chapter";
  const source = "Behrman painted the final leaf on the wall during the storm.";
  const citation = {
    source_id: "S1", book_id: bookId, filename: "synthetic.txt", chapter: 1,
    chunk_index: 0, chapter_id: chapterId, source_unit_ids: ["test-unit"],
    canonical_version: "test-version", source_start: 0, source_end: source.length,
    evidence_start: 0, evidence_end: source.length, source_locator: { page: 1 },
    text: source, excerpt: source, evidence_text: source, precision: "span", score: 1,
  };
  await page.route("**/backend/**", async route => {
    const url = new URL(route.request().url());
    const path = url.pathname.replace(/^\/backend/, "");
    let body: unknown = [];
    if (path === "/auth/me") body = { id: "test-owner", email: "reader@example.test", library_count: 1 };
    else if (path === "/storage/books") body = [];
    else if (path === `/storage/books/${bookId}`) body = {
      id: bookId, title: "Synthetic leaf", filename: "synthetic.txt", status: "ready",
      source_format: "txt", extraction_status: "ready", source_language: "en",
      canonical_version: "test-version", chapter_count: 1, character_count: 0,
      created_at: "2026-01-01T00:00:00Z",
    };
    else if (path === "/ingestion/jobs") body = [];
    else if (path === `/translation/books/${bookId}/chapters`) body = [
      { id: chapterId, ordinal: 1, title: "The leaf", unit_count: 1, translations: [] },
    ];
    else if (path === `/translation/books/${bookId}/jobs`) body = [];
    else if (path === "/chat/conversations") body = [
      { id: "test-conversation", book_id: bookId, title: "The leaf" },
    ];
    else if (path === "/chat/conversations/test-conversation/messages") body = [
      { role: "user", content: "Who painted the leaf?" },
      { role: "assistant", content: "Behrman painted the leaf [S1].", citations: [citation] },
    ];
    else if (path === `/translation/books/${bookId}/chapters/${chapterId}/reader`) body = {
      chapter_id: chapterId, chapter_title: "The leaf", total_units: 1, offset: 0, limit: 50,
      units: [{ unit_id: "test-unit", ordinal: 1, original: source, translated: null,
        revision: null, provider: null }],
    };
    else if (path === `/translation/books/${bookId}/highlights`) body = [];
    else if (path === `/translation/books/${bookId}/glossary`) body = [];
    else if (path === `/translation/books/${bookId}/characters`) body = [];
    else if (path === `/ingestion/books/${bookId}/source-span`) body = {
      text: source, locator: { page: 1 }, chapter_id: chapterId,
    };
    await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
  });

  await page.goto(`/books/${bookId}?tab=chat`);
  await expect(page.getByText("Behrman painted the leaf [S1].")).toBeVisible();
  await expect(page.getByText("Có dẫn nguồn", { exact: true })).toBeVisible();
  await expect(page.getByText("Grounded", { exact: true })).toHaveCount(0);
  await page.getByRole("link", { name: "Open in Reader" }).click();
  await expect(page.getByRole("complementary", { name: "Source passage" })).toBeVisible();
  await expect(page.getByRole("complementary", { name: "Source passage" })).toContainText(source);
});
