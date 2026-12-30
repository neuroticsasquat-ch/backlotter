/* eslint-disable react-refresh/only-export-components -- route files intentionally export loader + meta alongside the component */
import { data } from "react-router";
import type { Route } from "./+types/not-found";
import { NotFoundPage } from "@/components/NotFoundPage";
import { SITE_NAME } from "@/lib/seo";

/** Returned and not thrown, so no ErrorBoundary and no error report is involved. */
export function loader() {
  return data(null, { status: 404 });
}

/** A title alone: `buildMeta` would name this address as canonical. */
export function meta(): Route.MetaDescriptors {
  return [{ title: `Page not found — ${SITE_NAME}` }];
}

/** Every address no other route serves (NEU-3406). */
export default function NotFoundRoute() {
  return <NotFoundPage />;
}
