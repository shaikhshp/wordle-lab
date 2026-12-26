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
    const credits = page.getByText(/AI assistance/);
    const footer = page.getByRole("contentinfo");
    const footerText = "Sulaiman Shaikh · Independent of the New York Times";
    await expect(footer).toHaveText(footerText);
    await expect(credits).toHaveCount(0);
    await expect(page.locator(".brand img")).toHaveAttribute(
      "src",
      "./recap.svg",
    );
    await page.getByLabel("Feedback", { exact: true }).fill("BYYBB");
    await click("Add clue");
    await expect(page.locator(".bigword")).toHaveText("BROND");
    await click("Review game");
    await expect(page.getByText(/Enter a solution to replay/)).toBeVisible();
    await expect(page.locator(".review-turn tbody tr")).toHaveCount(5);
    await expect(page.locator(".review-answers .pool")).toBeHidden();
    await page.getByText("Remaining answers (69)").click();
    await expect(page.locator(".review-answers .pool")).toContainText("CIGAR");
    await click("Save game");
    await click("History");
    await expect(page.getByText(/unfinished 1\/6/)).toBeVisible();
    await click("Starters");
    await click("RAISE");
    await expect(page.getByText("Compare · 2/5")).toBeVisible();
    await click("Solver");
    await expect(page.getByText("Turn 4", { exact: true })).toBeVisible();
    await click("Settings");
    await expect(
      page.getByRole("heading", { name: "About Wordle Lab" }),
    ).toBeVisible();
    await expect(
      page.locator(".about").getByText(/AI assistance/),
    ).toBeVisible();
    await expect(footer).toHaveText(footerText);
    await page.getByText("Light theme").click();
    await click("Review");
    await expect(credits).toHaveCount(0);
    await page.getByPlaceholder("crane slate aster").fill("crane slate aster");
    await click("Analyze game");
    await click("Your game turn 2, SLATE, YBYYY");
    await expect(page.getByText(/Switched dictionaries/)).toBeVisible();
    await page.getByText("Remaining answers (1)").click();
    await expect(page.locator(".review-answers .pool")).toHaveText("ASTER");
    await click("Fallback solver turn 2, ASTER, GGGGG");
    await expect(page.locator(".review-turn tbody tr")).toHaveCount(1);
    await expect(page.locator(".review-answers")).toHaveCount(0);
    await page.getByPlaceholder("crane slate aster").fill("tarse cigar");
    await click("Analyze game");
    await click("Optimal policy turn 2, BROND, BYBBB");
    await expect(page.locator(".review-turn tbody tr").first()).toContainText(
      "BROND",
    );
    await expect(page.locator(".review-turn tbody tr").first()).toContainText(
      "100.0",
    );
    await page.getByText("Remaining answers (10)").click();
    await expect(page.locator(".review-answers .pool")).toContainText("CIGAR");
    await click("Your game turn 1, TARSE, BYYBB");
    await expect(page.locator(".review-answers .pool")).toBeHidden();
    await click("Optimal policy turn 4, CIGAR, GGGGG");
    await expect(
      page.locator(".review-board button[aria-pressed=true] .G"),
    ).toHaveCount(5);
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth),
    ).toBeLessThanOrEqual(width);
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
    await expect
      .poll(() =>
        page.locator(".brand img").evaluate((img) => img.naturalWidth),
      )
      .toBeGreaterThan(0);
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth),
    ).toBeLessThanOrEqual(width);
    expect(errors).toEqual([]);
  });

for (const width of [390, 1250])
  test("dictionary selection and Solver tiles " + width, async ({ page }) => {
    await page.setViewportSize({ width, height: 860 });
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    const click = (name) =>
      page.getByRole("button", { name, exact: true }).click();
    await page.goto("/");
    const dictionary = page.getByLabel("Dictionary", { exact: true });
    await expect(dictionary.locator("option")).toHaveCount(5);
    await click("Solver");
    const tree = page.getByRole("region", { name: "Decision tree" });
    const tiles = tree.locator(".tiles button");
    const target = page.getByLabel("Target word");
    await target.fill("aster");
    await expect(
      page.getByText("Fallback solver · Solved in 2/6"),
    ).toBeVisible();
    for (const tile of await tiles.all()) await tile.click();
    await expect(tree).toContainText("YYYYY · 1 historical");
    await click("Apply feedback");
    await expect(tree).toContainText("Feedback for ASTER");
    await click("Apply feedback");
    await expect(tree.getByRole("alert")).toBeVisible();
    for (const tile of await tiles.all()) {
      await tile.click();
      await tile.click();
    }
    await click("Apply feedback");
    await expect(tree.getByRole("heading", { name: "Solved" })).toBeVisible();
    await expect(tiles).toHaveCount(0);
    await click("Back");
    await expect(tiles).toHaveCount(5);
    await click("Root");
    for (let i = 0; i < 3; i++) await tiles.first().click();
    await expect(tiles.first()).toHaveClass("B");
    await target.fill("tears");
    await expect(
      page.getByText("Fallback solver · Solved in 2/6"),
    ).toBeVisible();
    await tree.getByText(/All feedback branches/).click();
    await click("GYYYY");
    await expect(tree).toContainText("Feedback for TEARS");
    await dictionary.selectOption("legacy");
    await expect(page.getByRole("alert")).toContainText("outside Legacy");
    await expect(tree).toContainText("Turn 1");
    await target.fill("aster");
    await dictionary.selectOption("combined");
    await expect(page.getByText(/One-turn solver · Solved/)).toBeVisible();
    await dictionary.selectOption("all");
    await expect(tree).toContainText("Feedback for TARES");
    await dictionary.selectOption("weighted");
    await expect(tree).toContainText("%");
    await expect(page.getByText(/One-turn solver · Solved/)).toBeVisible();
    await click("Turn 2");
    await expect(tree).toContainText("Feedback for ASTER");
    await click("Continue in Assistant");
    await expect(dictionary).toHaveValue("weighted");
    await expect(page.locator(".bigword")).toHaveText("ASTER");
    await click("Review game");
    await expect(page.locator(".review-turn")).toContainText("weighted");
    await click("Save game");
    await dictionary.selectOption("auto");
    await click("History");
    await page.getByRole("button", { name: /Weighted adaptive/ }).click();
    await expect(dictionary).toHaveValue("weighted");
    await page.reload();
    await expect(dictionary).toHaveValue("weighted");
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth),
    ).toBeLessThanOrEqual(width);
    expect(errors).toEqual([]);
  });
