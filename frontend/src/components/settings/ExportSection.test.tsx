import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { env } from "@/env";
import { server } from "@/test/msw/server";
import { invalidCredentialsResponse } from "@/test/msw/handlers";
import { ExportSection } from "./ExportSection";

const FILENAME = "backlotter-export-2026-11-30.json";
const DOCUMENT = { schema_version: 1, account: { email: "reader@example.com" } };

/** What the page handed the browser to save: each blob URL made, and each link clicked. */
let saved: { blobs: Blob[]; names: string[]; revoked: string[] };
const originalCreate = URL.createObjectURL;
const originalRevoke = URL.revokeObjectURL;

beforeEach(() => {
  saved = { blobs: [], names: [], revoked: [] };
  // jsdom implements neither half of a blob download, so both are stood in for here. Only the
  // two statics are replaced: MSW itself constructs `URL`s.
  URL.createObjectURL = (blob: Blob) => {
    saved.blobs.push(blob);
    return `blob:export-${saved.blobs.length}`;
  };
  URL.revokeObjectURL = (url: string) => {
    saved.revoked.push(url);
  };
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
    this: HTMLAnchorElement,
  ) {
    saved.names.push(this.download);
  });
});

afterEach(() => {
  URL.createObjectURL = originalCreate;
  URL.revokeObjectURL = originalRevoke;
  vi.restoreAllMocks();
});

/** The export route, answering as the API does, and the bodies it was sent. */
function exportHandler(respond: () => Response) {
  const bodies: unknown[] = [];
  server.use(
    http.post(`${env.apiBaseUrl}/me/export`, async ({ request }) => {
      bodies.push(await request.json());
      return respond();
    }),
  );
  return bodies;
}

const attachment = () =>
  HttpResponse.json(DOCUMENT, {
    headers: {
      "Content-Disposition": `attachment; filename="${FILENAME}"`,
      "Cache-Control": "no-store",
    },
  });

async function download(password: string) {
  render(<ExportSection />);
  await userEvent.type(screen.getByLabelText(/current password/i), password);
  await userEvent.click(screen.getByRole("button", { name: /^download$/i }));
}

describe("ExportSection", () => {
  it("says what the file holds and what it never does", () => {
    render(<ExportSection />);

    const section = screen.getByRole("form", { name: /download your data/i });
    expect(section).toHaveTextContent(/your account details and settings/i);
    expect(section).toHaveTextContent(/follow/i);
    expect(section).toHaveTextContent(/imports/i);
    expect(section).toHaveTextContent(/emails we have sent you/i);
    expect(section).toHaveTextContent(/sessions and your sign-in attempts/i);
    expect(section).toHaveTextContent(/no passwords or tokens/i);
  });

  it("posts the password and saves the response under the name the API gave it", async () => {
    const bodies = exportHandler(attachment);

    await download("hunter2hunter2");

    expect(await screen.findByRole("status")).toHaveTextContent(/downloaded/i);
    expect(bodies).toEqual([{ current_password: "hunter2hunter2" }]);
    expect(saved.names).toEqual([FILENAME]);
    expect(JSON.parse(await saved.blobs[0].text())).toEqual(DOCUMENT);
    expect(screen.getByLabelText(/current password/i)).toHaveValue("");
    await vi.waitFor(() => expect(saved.revoked).toEqual(["blob:export-1"]));
  });

  it("falls back to a JSON name when the response names no file", async () => {
    exportHandler(() => HttpResponse.json(DOCUMENT));

    await download("hunter2hunter2");

    await screen.findByRole("status");
    expect(saved.names).toEqual(["backlotter-export.json"]);
  });

  it("says the password is wrong and saves nothing", async () => {
    exportHandler(invalidCredentialsResponse);

    await download("not-my-password");

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "That is not your current password.",
    );
    expect(saved.blobs).toEqual([]);
    expect(saved.names).toEqual([]);
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("asks for a few minutes' wait when the export bucket is spent", async () => {
    exportHandler(() =>
      HttpResponse.json(
        { detail: "rate_limited", bucket: "export", retry_after: 300 },
        { status: 429, headers: { "Retry-After": "300" } },
      ),
    );

    await download("hunter2hunter2");

    expect(await screen.findByRole("alert")).toHaveTextContent(/try again in a few minutes/i);
    expect(saved.names).toEqual([]);
  });
});
