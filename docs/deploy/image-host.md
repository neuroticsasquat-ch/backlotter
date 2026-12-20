# The image host — runbook

`images.backlotter.com` serves every TMDB image we show, from the R2 bucket `backlotter-images`, on the
site's own Worker, `upcoming-movies-frontend`. An image the bucket lacks is fetched from TMDB,
stored and returned in the same request.

- **Why and what:** [ADR-0036](../adr/0036-we-serve-tmdb-images-from-our-own-host-and-let-every-copy-expire.md),
  [project spec](../specs/bl-self-hosted-images-project-spec.md) §5. Glossary: *image host*,
  *stored image*, *image coverage* (`CONTEXT.md` → *Images*).
- **Code:** `frontend/src/lib/image-host.ts` (the answers), `frontend/workers/app.ts` (checks the
  hostname first), `frontend/cloudflare.config.ts` (the domain and the `IMAGES` binding).
- **Ages (IM-3):** the daily images job (a later ticket, NEU-3106) renews a stored image at 120
  days, the bucket deletes it at 150, a browser keeps it 30. Until that job exists, nothing renews:
  an image the site keeps asking for is fetched again once the bucket has deleted it. 180 at most, inside the 6 months TMDB's terms allow. Do not lengthen any of
  them without reading the terms again.

## 1. Set up the bucket

Before the merge that binds it: **the deploy fails while the bucket does not exist.**

1. Open the Cloudflare dashboard → **R2 object storage** → **Create bucket**.
2. Name it `backlotter-images`. Leave the location on automatic and the storage class on Standard.
3. Open the bucket → **Settings** → **Object lifecycle rules** → **Add rule**.
4. Name it `expire-after-150-days`. Apply it to **all objects** (no prefix).
5. Under **Delete uploaded objects after this amount of time**, enter `150` days.
6. **Add rule**. Leave public access and custom domains off: the Worker is the only way in.

Expected: the rule list shows one rule, deleting objects after 150 days.

## 2. Deploy

Workers Builds deploys the merge to `main` (`AGENTS.md` → *Frontend*). It adds the domain
`images.backlotter.com` and binds the bucket as `IMAGES`. Redeploy by merging, never with the
dashboard's *Retry build*: that reports the branch name as the release and turns the entity-page
cache off.

Expected: the Worker's **Settings** → **Domains & Routes** lists `backlotter.com` and
`images.backlotter.com`, and its **Bindings** lists `IMAGES` → `backlotter-images`.

## 3. Check it

Use a poster nobody has requested yet: a film's `poster_path` that no page has loaded, at a stored
size (`w92`, `w154`, `w185`, `w342` or `w780`). Put its file name in the `curl` below.

```bash
curl -s -o /dev/null -D - https://images.backlotter.com/w185/<poster-file>.jpg
```

The same request again.

| Request | Expected |
| --- | --- |
| A poster, first time | `200`, `X-Backlotter-Image: FETCHED` |
| The same, again | `200`, `X-Backlotter-Image: STORED` |
| Either `200` | `Cache-Control: public, max-age=2592000, immutable`, the `Content-Type` TMDB gives it |
| `/w500/<poster-file>.jpg` | `404` |
| `/w185/<poster-file>.svg` | `404` |
| `/feed` | `404` |
| A file TMDB does not have | `404`, `Cache-Control: public, max-age=300` |
| `https://backlotter.com/w185/<poster-file>.jpg` | the site's own `404` page, no image |

A `502` with `Cache-Control: no-store` means TMDB failed or answered something that is not an
image. It is reported to Bugsink, grouped as `image-host / <cause> / <status>`.

### If `curl` gets a challenge

`backlotter.com` pages answer some non-browser clients with a Cloudflare challenge. Mail clients and
social previews fetch images that way, so a challenged image host would break both (spec §5.4).
If the `curl` above returns a `403` or a challenge page, not an image:

1. Open the Cloudflare dashboard → the `backlotter.com` zone → **Security** → **WAF** → **Custom rules**.
2. **Create rule**, named `skip challenge on the image host`.
3. Set the field **Hostname**, operator **equals**, value `images.backlotter.com`.
4. Set the action **Skip**, and tick every other security feature offered: the rule is for this
   hostname only.
5. **Deploy**, and run the `curl` again.

Expected: `200` with an image. If it never was challenged, add nothing.

## 4. Monitor it

1. In Uptime Kuma, add a monitor of type **HTTP(s)**.
2. Name it `backlotter image host`, set the URL to one franchise poster
   (`https://images.backlotter.com/w342/<franchise-poster-file>.jpg`), the method to `GET`, and
   accepted status codes to `200-299`.
3. Save. Expected: it goes green.

A franchise poster, because it is one of only 587 and never leaves the catalog.

## 5. Roll back

Before the site is pointed at the host, nothing uses it: to undo the host itself, revert the PR that
added it. The deploy removes the domain and the binding; the bucket stays until emptied (§6).

Once the site and the digest point at it, nothing sends a reader to TMDB when our host fails
(IM-8): the rollback is a revert.

1. Revert the PR that pointed the site and the digest at the image host (*bl: Self-Hosted
   Images*, the switch, IM-10). Both halves are one PR, so one revert covers both.
2. Merge the revert. The frontend deploys on merge; the digest's `TMDB_IMAGE_BASE` default comes
   back with the backend deploy.
3. If either `VITE_TMDB_IMAGE_BASE` (Workers Builds) or `TMDB_IMAGE_BASE` (the two Coolify
   resources) was set by hand, put it back to TMDB's address too. A value set by hand pins
   that half against the revert, which is why the switch deleted them.

Mail already sent keeps pointing at the image host, so its images stop loading once the domain is
removed (§6).

## 6. Empty it (IM-12)

When TMDB's terms need the copies gone, or the project ends. Deletes are free on R2.

1. Roll back as above, so nothing points at the host.
2. Remove `images.backlotter.com` from `domains` in `frontend/cloudflare.config.ts`, and merge.
   Expected: **Domains & Routes** no longer lists it.
3. In the bucket's **Settings** → **Object lifecycle rules**, change the rule to delete after
   `1` day.
4. Wait a day, then open the bucket. Expected: it is empty.
