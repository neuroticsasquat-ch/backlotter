# ADR-0036 — We serve TMDB's images from our own host, and let every copy expire

**Status:** Accepted 2026-12-17, not yet built (*bl: Self-Hosted Images*, spec
[`../specs/bl-self-hosted-images-project-spec.md`](../specs/bl-self-hosted-images-project-spec.md)).

## Context

Every image on the site loads from `image.tmdb.org`, so its outages are ours and every reader's
browser contacts it. TMDB's API terms (last updated 2023-10-20) bar caching "any information"
from them for longer than 6 months, bar derivatives, and require all cached content to be deleted
when access ends.

## Decision

1. **`images.backlotter.com` serves every image**, from an R2 bucket, on the site's own Worker. An
   image it does not hold is fetched from TMDB, stored and returned in the same request.
2. **No copy is permanent.** A daily job renews a stored image at 120 days, the bucket deletes it at
   150, and a browser may keep it for 30. That is 180 days at most.
3. **The bucket is the only record of what is stored.** The job lists it and compares it with the
   catalog. There is no table.
4. **TMDB's own sizes are stored unchanged.** We resize nothing.

## Considered options

- **A strict mirror, no fetch on demand.** A new film's poster would be broken until the next job
  run, or every read model would need to know what is stored.
- **Fetch on demand, no job.** Pages nobody had opened would lose their images in a TMDB outage.
- **A Worker of its own.** Images would survive a bad site deploy, at the cost of a second project
  to build, test and deploy for about a hundred lines.
- **A table of stored images.** It drifts every time the bucket expires a file or the Worker stores
  one.
- **Falling back to TMDB from the browser when our host fails.** It brings back the contact this
  removes. The rollback is a revert.

## Consequences

- The site still depends on TMDB for images: a TMDB outage of more than 30 days starts to lose them.
- A broken frontend deploy can break images, in mail already sent as well as on the site.
- Expiry looks like waste, since an image path never changes its content. It is there for the terms.
  Do not lengthen it without reading them again.
