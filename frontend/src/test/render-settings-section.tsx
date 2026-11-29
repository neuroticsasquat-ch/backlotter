import type { ReactElement } from "react";
import { render } from "@testing-library/react";
import { createRoutesStub } from "react-router";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AuthProvider } from "@/components/AuthContext";
import { server } from "@/test/msw/server";
import { meHandler } from "@/test/msw/me";
import { settingsHandlers } from "@/test/msw/settings";

/**
 * One settings section on its own, with what the page gives it: a router for its links, a
 * query client, and a signed-in account (entitled unless the test says otherwise, since the
 * delivery sections read `/me/settings` only for one). Returns the settings row's handlers so a
 * test can read back what was saved.
 */
export function renderSettingsSection(
  ui: ReactElement,
  {
    me = { entitled: true },
    settings = settingsHandlers(),
  }: { me?: Parameters<typeof meHandler>[0]; settings?: ReturnType<typeof settingsHandlers> } = {},
) {
  server.use(meHandler(me), ...settings.handlers);
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const Stub = createRoutesStub([{ path: "/me/settings", Component: () => ui }]);
  render(
    <QueryClientProvider client={qc}>
      <AuthProvider>
        <Stub initialEntries={["/me/settings"]} />
      </AuthProvider>
    </QueryClientProvider>,
  );
  return settings;
}
