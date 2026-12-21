import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// `env` reads `import.meta.env` once, at module load, so each case stubs first and imports after.
async function loadEnv() {
  vi.resetModules();
  return (await import("@/env")).env;
}

describe("env.tmdbImageBase", () => {
  beforeEach(() => {
    // A developer's shell or .env.local may set it; the fallback cases must not depend on that.
    vi.stubEnv("VITE_TMDB_IMAGE_BASE", undefined);
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("falls back to our image host in a production build", async () => {
    vi.stubEnv("PROD", true);
    vi.stubEnv("DEV", false);
    expect((await loadEnv()).tmdbImageBase).toBe("https://images.backlotter.com");
  });

  it("falls back to TMDB in development and tests", async () => {
    vi.stubEnv("PROD", false);
    expect((await loadEnv()).tmdbImageBase).toBe("https://image.tmdb.org/t/p");
  });

  it("lets VITE_TMDB_IMAGE_BASE override the fallback", async () => {
    vi.stubEnv("PROD", true);
    vi.stubEnv("VITE_TMDB_IMAGE_BASE", "https://img.example.test/t/p");
    expect((await loadEnv()).tmdbImageBase).toBe("https://img.example.test/t/p");
  });
});
