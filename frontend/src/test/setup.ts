import "@testing-library/jest-dom/vitest";
import { afterAll, afterEach, beforeAll } from "vitest";
import { cleanup, configure } from "@testing-library/react";
import { server } from "./msw/server";
import { clearTimelineHint } from "@/lib/timeline-hint";

// How long `findBy*` and `waitFor` wait, in place of 1 second. With the whole suite running, a
// file's first `/me` answer can take longer than that. It costs a passing test nothing.
configure({ asyncUtilTimeout: 3_000 });

// jsdom does not implement some browser APIs used by UI primitives; polyfill them.
if (typeof window !== "undefined") {
  window.HTMLElement.prototype.hasPointerCapture = () => false;
  window.HTMLElement.prototype.setPointerCapture = () => undefined;
  window.HTMLElement.prototype.releasePointerCapture = () => undefined;
  window.HTMLElement.prototype.scrollIntoView = () => undefined;
  class ResizeObserverStub {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  (window as unknown as { ResizeObserver: typeof ResizeObserver }).ResizeObserver ??=
    ResizeObserverStub as unknown as typeof ResizeObserver;
  // jsdom has `<dialog>` and its `open` attribute but not its methods. The stand-ins open and
  // close it, and closing fires `close` as a browser does, so a component's `onClose` runs. A
  // browser fires it a task later; here it is at once, which no test relies on.
  const dialog = window.HTMLDialogElement.prototype;
  dialog.showModal ??= function (this: HTMLDialogElement) {
    this.open = true;
  };
  dialog.close ??= function (this: HTMLDialogElement) {
    if (!this.open) return;
    this.open = false;
    this.dispatchEvent(new Event("close"));
  };
}

beforeAll(() => server.listen({ onUnhandledFrame: "error" }));
afterEach(() => {
  cleanup();
  server.resetHandlers();
  // jsdom's cookie jar outlives a test: an entitled `/me` in one would otherwise hand the next
  // one a timeline hint it never asked for (NEU-1468).
  clearTimelineHint();
});
afterAll(() => server.close());
