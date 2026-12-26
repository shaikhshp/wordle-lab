import { test, expect } from "@playwright/test";
for (const width of [390, 1250])
  test("game flow " + width, async ({ page }) => {
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await page.setViewportSize({ width, height: 860 });
    const click = (name) =>
      page.getByRole("button", { name, exact: true }).click();
    await page.goto("/");
    await click("Use TARSE");
    await page.getByLabel("Feedback", { exact: true }).fill("BYYBB");
    await click("Add clue");
    await expect(page.locator(".bigword")).toHaveText("BROND");
    await click("Review game");
    await click("Save game");
    await click("History");
    await expect(page.getByText(/unfinished 1\/6/)).toBeVisible();
    await click("Starters");
    await click("RAISE");
    await expect(page.getByText("Compare · 2/5")).toBeVisible();
    await click("Solver");
    await expect(page.getByText("Turn 4", { exact: true })).toBeVisible();
    await click("Settings");
    await page.getByText("Light theme").click();
    await click("Review");
    await page.getByPlaceholder("crane slate aster").fill("crane slate aster");
    await click("Analyze game");
    await expect(page.getByText(/Switched dictionaries/)).toBeVisible();
    await click("Assistant");
    await click("Undo");
    await page.getByText("Import previous turns").click();
    await page
      .getByPlaceholder("tarse:BYYBB,brond:BYBBB")
      .fill("crane:BYYBY,slate:YBYYY");
    await click("Replace clues");
    await expect(page.locator(".bigword")).toHaveText("ASTER");
    await page.evaluate(() => navigator.serviceWorker.ready.then(() => true));
    await page.reload();
    await expect(page.locator(".bigword")).toHaveText("ASTER");
    await page.context().setOffline(true);
    await page.reload();
    await expect(page.locator(".bigword")).toHaveText("ASTER");
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth),
    ).toBeLessThanOrEqual(width);
    expect(errors).toEqual([]);
  });
