import { expect, type Locator, type Page } from "@playwright/test";

/** A page fitting the viewport can still have one-letter table columns. */
export async function expectReadableTable(page: Page, table: Locator, minimumWidths: number[], rows: number) {
  await expect(table.getByRole("row")).toHaveCount(rows + 1);
  await expect(table.getByRole("columnheader")).toHaveCount(minimumWidths.length);
  await expect.poll(async () => {
    const measured = await table.getByRole("columnheader").evaluateAll(headers =>
      headers.map(header => header.getBoundingClientRect().width));
    return measured.every((width, index) => width >= minimumWidths[index] - 1);
  }).toBe(true);
  const widths = await table.getByRole("columnheader").evaluateAll(headers =>
    headers.map(header => header.getBoundingClientRect().width));
  expect(widths).toHaveLength(minimumWidths.length);
  widths.forEach((width, index) => expect(width).toBeGreaterThanOrEqual(minimumWidths[index] - 1));
  const heights = await table.locator("tbody tr").evaluateAll(items =>
    items.map(row => row.getBoundingClientRect().height));
  expect(Math.max(...heights)).toBeLessThan(200);
  expect((await table.boundingBox())!.height).toBeLessThan(200 * rows + 100);

  const scroll = table.locator('xpath=ancestor::*[@role="region" and @tabindex="0"][1]');
  await expect(scroll).toHaveCount(1);
  await expect.poll(() => scroll.evaluate(element => element.scrollWidth - element.clientWidth)).toBeGreaterThan(100);
  await scroll.evaluate(element => { element.scrollLeft = 0; });
  await scroll.focus();
  await expect(scroll).toBeFocused();
  await scroll.press("ArrowRight");
  await expect.poll(() => scroll.evaluate(element => element.scrollLeft)).toBeGreaterThan(0);
  await expect.poll(() => page.evaluate(() =>
    document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
}
