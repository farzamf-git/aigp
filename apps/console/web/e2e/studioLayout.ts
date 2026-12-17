import { expect, type Page } from "@playwright/test";

export async function expectStudioFits(page: Page, plane: "control" | "build") {
  const studio = page.locator(`.${plane}-studio`);
  await expect(studio).toBeVisible();
  await expect.poll(() => studio.evaluate(element => {
    const available = element.closest(".studio-layout")!.getBoundingClientRect();
    return [element, ...element.children].every(panel => {
      const bounds = panel.getBoundingClientRect();
      return bounds.left >= available.left - 1 && bounds.right <= available.right + 1;
    });
  }), { message: `${plane} panels must fit the content area beside the cabinet` }).toBe(true);
  const editor = studio.locator(".configuration-studio textarea").first();
  await expect(editor).toBeVisible();
  expect(await editor.evaluate(element => {
    const panel = element.closest(".configuration-studio")!.getBoundingClientRect();
    const bounds = element.getBoundingClientRect();
    return bounds.left >= panel.left && bounds.right <= panel.right;
  }), "The generated configuration editor must remain inside its visible panel").toBe(true);
  if (plane === "control") {
    expect(await studio.locator(".binding-flow").evaluate(element => {
      const nodes = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
      let node: Node | null;
      while ((node = nodes.nextNode())) {
        for (const word of (node.textContent ?? "").matchAll(/[A-Za-z]+/g)) {
          const range = document.createRange();
          range.setStart(node, word.index!);
          range.setEnd(node, word.index! + word[0].length);
          if (range.getClientRects().length !== 1) return false;
        }
      }
      return true;
    }), "Binding diagram labels must keep whole words readable").toBe(true);
  }
}
