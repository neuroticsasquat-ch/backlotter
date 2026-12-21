import { bindings, type CloudflareConfig } from "cf/config";

// The Worker's deploy configuration, read by `@cloudflare/vite-plugin` (v2) and the `cf` CLI.
// It replaced wrangler.jsonc: v2 of the plugin refuses to build while a Wrangler config exists,
// and Wrangler cannot deploy what v2 builds, so deploys are `cf deploy`.
//
// Secrets are deliberately not declared here. `bindings.secret()` makes a secret required, and
// a deploy then fails if it is unset on the Worker, which `SENTRY_TEST_ERROR_TOKEN` is meant to
// be most of the time. `cf deploy` keeps the Worker's existing secrets whether or not they are
// declared. They are set with `cf workers secrets update <NAME> --worker upcoming-movies-frontend
// --type secret_text`: `SENTRY_DSN`, `SSR_ORIGIN_SECRET` and `SENTRY_TEST_ERROR_TOKEN`, typed in
// `workers/app.ts` and `lib/load-context.ts`.
//
// `satisfies CloudflareConfig`, not `defineConfig(...)`: worker-configuration.d.ts infers the
// global `Env` from this export's type, and `defineConfig`'s checked generic depends on `Env`
// in turn, a cycle tsc settles as an empty `Env` without reporting it.
export default {
  worker: {
    name: "upcoming-movies-frontend",
    compatibilityDate: "2025-04-01",
    compatibilityFlags: ["nodejs_compat"],
    entrypoint: "./workers/app.ts",
    observability: { enabled: true },
    env: {
      // Local dev overrides it from .dev.vars.
      API_BASE_URL: bindings.text("https://api.backlotter.com"),
      // The image host's bucket (NEU-3104, ADR-0036). It must exist before the first deploy that
      // binds it, or that deploy fails: docs/deploy/image-host.md.
      IMAGES: bindings.r2({ name: "backlotter-images" }),
    },
    // `images.backlotter.com` is served by this Worker too; `workers/app.ts` checks the hostname
    // first, so no page is served on it and no image on `backlotter.com`.
    domains: ["backlotter.com", "images.backlotter.com"],
  },
} satisfies CloudflareConfig;
