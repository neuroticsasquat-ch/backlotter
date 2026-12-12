// The Worker's `Env`, inferred from the `env` bindings in cloudflare.config.ts, so the two
// cannot drift. These are the lines `cf workers types` writes at the top of
// .cloudflare/types/index.d.ts; the rest of that file is the Workers runtime types, which this
// project takes from @cloudflare/workers-types instead. Secrets are not in the config (see
// there), so `workers/app.ts` and `lib/load-context.ts` declare them.
type __CloudflareWorkerConfig = import("cf/config").UnwrapConfig<
  import("cf/config").UnwrapConfig<typeof import("./cloudflare.config").default>["worker"]
>;
// Through an alias: an interface cannot extend an `import()` type directly, and skipLibCheck
// would hide the error in this .d.ts, leaving `Env` empty.
type __CloudflareEnv = import("cf/config").InferEnv<__CloudflareWorkerConfig>;
interface Env extends __CloudflareEnv {}
