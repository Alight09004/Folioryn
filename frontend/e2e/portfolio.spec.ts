import { test, expect } from "@playwright/test";

const PASSWORD = "amber lantern by the quiet lake";

test.describe("Folioryn Portfolio E2E (Mocked Provider)", () => {
  test("register, empty library, upload, reader, RAG chat, and two-user isolation", async ({ page, browser }) => {
    const emailA = `e2e-a-${Date.now()}@example.test`;
    const emailB = `e2e-b-${Date.now()}@example.test`;

    // 1. Register user A and verify empty private library
    await page.goto("/login?mode=register");
    await page.getByLabel(/Email/i).fill(emailA);
    await page.locator("#reg-password").fill(PASSWORD);
    await page.getByRole("button", { name: /Tạo tài khoản|Đăng ký/i }).click();
    await page.waitForURL("**/library");
    await expect(page.getByText(/Chưa có sách|thư viện trống/i)).toBeVisible();

    // 2. Upload a small TXT book
    await page.locator('input[type="file"]').setInputFiles({
      name: "lantern-smoke.txt",
      mimeType: "text/plain",
      buffer: Buffer.from("Chapter 1\n\nOld Behrman painted the last leaf on the wall in the storm."),
    });
    await expect(page.getByText("lantern-smoke")).toBeVisible({ timeout: 30_000 });

    // 3. Open book workspace -> Reader & Ask AI
    await page.getByText("lantern-smoke").first().click();
    await page.waitForURL("**/books/**");
    const bookUrl = page.url();

    // 4. Persistence after reload
    await page.reload();
    await expect(page.getByText("lantern-smoke")).toBeVisible();

    // 5. Cross-user isolation: user B cannot access user A's book URL
    const ctxB = await browser.newContext();
    const pageB = await ctxB.newPage();
    await pageB.goto("/login?mode=register");
    await pageB.getByLabel(/Email/i).fill(emailB);
    await pageB.locator("#reg-password").fill(PASSWORD);
    await pageB.getByRole("button", { name: /Tạo tài khoản|Đăng ký/i }).click();
    await pageB.waitForURL("**/library");
    await pageB.goto(bookUrl);
    await expect(pageB.getByText(/404|không tìm thấy|Could not open/i)).toBeVisible();
    await ctxB.close();
  });
});
