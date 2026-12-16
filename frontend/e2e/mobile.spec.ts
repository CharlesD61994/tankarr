import { expect, test } from "@playwright/test";

for (const width of [360, 390, 768]) {
  test(`mobile ${width}: navigate and add a series with reachable dialog actions`, async ({ page }) => {
    await page.setViewportSize({ width, height: 740 });
    const work = { id: "catalogue-mobile", title: "A Long Series Title That Must Remain Readable on a Small Phone", authors: ["Test Author"], description: "Description ".repeat(80), status: "ended", volume_count: 10, chapter_count: 54, in_library: false, work_type: "Manga" };
    await page.route("**/api/search?*", route => route.fulfill({ json: { works: [work], results: [work], errors: [] } }));
    await page.route("**/api/manga/catalogue-mobile/preview?*", route => route.fulfill({ json: work }));
    let submitted: Record<string, unknown> | undefined;
    await page.route("**/api/manga", route => {
      if (route.request().method() !== "POST") return route.continue();
      submitted = route.request().postDataJSON();
      return route.fulfill({ json: { id: "browser-000", queued: 0 } });
    });
    await page.goto("/");
    await expect(page.locator(".poster-card").first()).toBeVisible();
    await expect(page.locator(".sidebar")).not.toBeVisible();
    await page.getByRole("button", { name: "Open navigation" }).click();
    const menu = page.getByRole("dialog", { name: "Navigation" });
    await expect(menu.getByRole("link", { name: "Settings", exact: true })).toBeVisible();
    await menu.getByRole("link", { name: "Add New", exact: true }).click();
    await expect(menu).not.toBeVisible();
    const search = page.getByRole("searchbox", { name: "Search the catalogue" });
    await search.fill("Test series");
    await search.press("Enter");
    await page.locator(".result-card").getByRole("button", { name: "Add", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: `Add ${work.title}` });
    await expect(dialog.getByLabel("Reading language")).toBeVisible();
    const save = dialog.getByRole("button", { name: "Add to library", exact: true });
    await expect(save).toBeEnabled();
    if (width === 390) await page.screenshot({ path: test.info().outputPath("add-series-phone.png") });
    // Model the space left above an on-screen keyboard.
    await page.setViewportSize({ width, height: 430 });
    await expect(save).toBeInViewport();
    const bounds = await save.boundingBox();
    expect(bounds!.y + bounds!.height).toBeLessThanOrEqual(430);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
    await save.click();
    await expect(page).toHaveURL(/#\/series\/browser-000$/);
    expect(submitted).toMatchObject({ manga_id: "catalogue-mobile", language: "en", monitor_mode: "all" });
  });
}

test("mobile navigation closes with Escape and restores focus", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/#/wanted");
  const toggle = page.getByRole("button", { name: "Open navigation" });
  await toggle.click();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog", { name: "Navigation" })).not.toBeVisible();
  await expect(toggle).toBeFocused();
  await toggle.click();
  await page.setViewportSize({ width: 1280, height: 800 });
  await expect(page.getByRole("dialog", { name: "Navigation" })).not.toBeVisible();
  await expect(page.locator(".sidebar")).toBeVisible();
});

test("mobile primary pages keep controls inside the viewport", async ({ page }) => {
  test.setTimeout(90_000);
  await page.setViewportSize({ width: 390, height: 844 });
  for (const route of ["", "series/browser-000", "wanted", "activity", "history", "import", "settings", "settings?tab=translation", "settings?tab=indexers", "settings?tab=reader", "settings?tab=security", "settings?tab=data", "system"]) {
    await page.goto(`/#/${route}`);
    await expect(page.locator(".content .page")).toBeVisible();
    await expect(page.locator(".content .spinner")).toHaveCount(0);
    const sizes = await page.locator(".content").evaluate(element => ({ width: element.clientWidth, scroll: element.scrollWidth }));
    expect(sizes.scroll, route).toBeLessThanOrEqual(sizes.width + 1);
    if (route === "settings") {
      await page.getByRole("combobox", { name: "Settings section", exact: true }).selectOption("translation");
      await expect(page).toHaveURL(/settings\?tab=translation$/);
    }
    await page.screenshot({ path: test.info().outputPath(`${route.replace(/[^a-z0-9-]/gi, "-") || "library"}-phone.png`) });
  }
});

test("portable covers: review a missing book and configure retries on a phone", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.route("**/api/manga/browser-000/covers", route => {
    const { action } = route.request().postDataJSON();
    const json = action === "state" ? {
      status: "no embedded Tankarr cover", isbn: "",
      discovery: { isbn: "9780306406157", sources: ["Google Books", "Open Library"] },
    } : {
      volumes: { "12": { verified: false, last: "missing", retry: true } },
      history: [], running: false,
      options: {
        automatic: true, assembly: true, embed: true, batch: true, retry: true,
        retry_hours: 24, retry_limit: 3, providers: ["Google Books", "Open Library"],
        publisher: "", minimum: [800, 1200], recommended: [1200, 1800], preferred: [1600, 2400],
      },
      edition: { kind: "standard", english_title: "", publisher: "" },
    };
    return route.fulfill({ json });
  });
  await page.goto("/#/series/browser-000");
  await expect(page.getByText("Official volume covers · English")).toHaveCount(1);
  await page.getByText("Official volume covers · English").click();
  await page.getByLabel("Hours between retries").fill("48");
  await expect(page.getByRole("button", { name: "Retry failed volumes" })).toBeDisabled();
  await page.getByText("Without a verified embedded cover (1)").click();
  await page.getByRole("button", { name: /Vol. 12.*Retry scheduled/ }).click();
  const dialog = page.getByRole("dialog", { name: /Choose cover.*12/ });
  await expect(dialog.getByText(/Discovered ISBN/)).toBeVisible();
  await page.setViewportSize({ width: 360, height: 480 });
  await dialog.getByText("Embed cover in CBZ").scrollIntoViewIfNeeded();
  await expect(dialog.getByText("Embed cover in CBZ")).toBeInViewport();
  for (const panel of await page.locator(".portable-covers").all()) {
    expect(await panel.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  }
});

test("hybrid controls and exact map fit a small phone",async ({page})=>{
  await page.setViewportSize({width:360,height:640});
  await page.route("**/api/library/publication",route=>route.fulfill({json:{
    active:false,configured:true,options:{},effective:{management:"automatic",publication:"legacy"},published:[]
  }}));
  await page.route("**/api/manga/browser-000/chapter-map", route => route.fulfill({json:{
    boundaries:[{volume:"1",first_chapter:"1",last_chapter:"7",confirmed:true,latest_after:true}],
    last_known_chapter:"9",suggestions:[],warnings:[],revision:"v1"
  }}));
  await page.goto("/#/series/browser-000");
  await page.getByText("Book management and library publication").click();
  await page.getByRole("combobox",{name:"Management",exact:true}).selectOption("hybrid");
  await page.getByRole("combobox",{name:"Reader library",exact:true}).selectOption("hybrid");
  await expect(page.getByRole("button",{name:"Save library settings"})).toBeEnabled();
  await page.getByRole("button",{name:"Set book boundaries",exact:true}).first().click();
  const dialog=page.getByRole("dialog",{name:"Set book boundaries"});
  await expect(dialog.getByLabel("Extended chapter map JSON")).toBeVisible();
  const preview=dialog.getByRole("button",{name:"Preview changes"});
  await preview.scrollIntoViewIfNeeded();
  await expect(preview).toBeInViewport();
  expect(await dialog.evaluate(el=>el.scrollWidth<=el.clientWidth+1)).toBeTruthy();
});
