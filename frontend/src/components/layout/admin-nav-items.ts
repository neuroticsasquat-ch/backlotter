/** Secondary navigation shown on every admin page (rendered by AdminLayout). Add a line
 *  here when a new admin page is introduced. */
export const ADMIN_NAV_ITEMS = [
  { label: "Ingestion", href: "/admin/ingest" },
  { label: "Feeds", href: "/admin/feeds" },
  { label: "Users", href: "/admin/users" },
  { label: "Resolution", href: "/admin/resolution" },
  { label: "Invites", href: "/admin/invites" },
  { label: "Waitlist", href: "/admin/waitlist" },
  { label: "Digest", href: "/admin/digest" },
] as const;
