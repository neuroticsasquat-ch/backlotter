import { screen } from "@testing-library/react";

/** The elements of a rendered legal page's section: what follows its `h2`, up to the next one. */
export function sectionElements(heading: string): Element[] {
  const elements: Element[] = [];
  let el = screen.getByRole("heading", { level: 2, name: heading }).nextElementSibling;
  while (el && el.tagName !== "H2") {
    elements.push(el);
    el = el.nextElementSibling;
  }
  return elements;
}

/** That section's text, so a sentence can be asserted in the section it belongs to. */
export function sectionText(heading: string): string {
  return sectionElements(heading)
    .map((el) => el.textContent)
    .join("");
}
