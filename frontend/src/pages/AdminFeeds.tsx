import { useId, useState, type FormEvent } from "react";
import {
  feedFormErrors,
  useCreateFeed,
  useDeleteFeed,
  useFeeds,
  useSetFeedEnabled,
  useUpdateFeed,
  type FeedChanges,
  type FeedFormErrors,
} from "@/api/feeds";
import type { Feed } from "@/api/types";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { formatRelativeDate } from "@/lib/format";

/** The fields Add and Edit share: a name and a URL, each with the server's refusal beside it.
 *  `checking` is whether the pending save fetches the URL (AF-8), which is what takes seconds,
 *  so the button can say so rather than a bare "Saving…". */
function FeedForm({
  initial,
  submitLabel,
  pending,
  checking,
  errors,
  onSubmit,
  onCancel,
}: {
  initial: { name: string; url: string };
  submitLabel: string;
  pending: boolean;
  checking: boolean;
  errors: FeedFormErrors;
  onSubmit: (values: { name: string; url: string }) => void;
  onCancel?: () => void;
}) {
  const nameId = useId();
  const urlId = useId();
  const nameErrorId = useId();
  const urlErrorId = useId();
  const [name, setName] = useState(initial.name);
  const [url, setUrl] = useState(initial.url);

  function submit(e: FormEvent) {
    e.preventDefault();
    onSubmit({ name: name.trim(), url: url.trim() });
  }

  return (
    <form onSubmit={submit} className="flex flex-wrap items-start gap-3" aria-busy={pending}>
      <div>
        <Label htmlFor={nameId}>Name</Label>
        <Input
          id={nameId}
          required
          // The backend caps a name at 80 (AF-6).
          maxLength={80}
          value={name}
          disabled={pending}
          onChange={(e) => setName(e.target.value)}
          aria-invalid={errors.name ? true : undefined}
          aria-describedby={errors.name ? nameErrorId : undefined}
          className="mt-1 w-56"
          autoComplete="off"
        />
        {errors.name && (
          <p id={nameErrorId} className="mt-1 text-xs text-red-600">
            {errors.name}
          </p>
        )}
      </div>
      <div>
        <Label htmlFor={urlId}>URL</Label>
        <Input
          id={urlId}
          type="url"
          required
          value={url}
          disabled={pending}
          onChange={(e) => setUrl(e.target.value)}
          aria-invalid={errors.url ? true : undefined}
          aria-describedby={errors.url ? urlErrorId : undefined}
          className="mt-1 w-96"
          autoComplete="off"
        />
        {errors.url && (
          <p id={urlErrorId} className="mt-1 text-xs text-red-600">
            {errors.url}
          </p>
        )}
      </div>
      <div className="mt-6 flex items-center gap-2">
        <Button type="submit" disabled={pending}>
          {pending ? (checking ? "Checking feed…" : "Saving…") : submitLabel}
        </Button>
        {onCancel && (
          <Button type="button" variant="outline" disabled={pending} onClick={onCancel}>
            Cancel
          </Button>
        )}
      </div>
      {errors.form && (
        <p role="alert" className="basis-full text-sm text-red-600">
          {errors.form}
        </p>
      )}
    </form>
  );
}

function AddFeed() {
  const create = useCreateFeed();
  const [errors, setErrors] = useState<FeedFormErrors>({});
  // Bumped on success so the form remounts empty; a refused save keeps what was typed.
  const [formKey, setFormKey] = useState(0);

  return (
    <section aria-labelledby="add-feed-heading" className="mt-6">
      <h2 id="add-feed-heading" className="text-lg font-semibold">
        Add a feed
      </h2>
      <div className="mt-2">
        <FeedForm
          key={formKey}
          initial={{ name: "", url: "" }}
          submitLabel="Add feed"
          pending={create.isPending}
          checking
          errors={errors}
          onSubmit={(values) => {
            setErrors({});
            create.mutate(values, {
              onSuccess: () => setFormKey((k) => k + 1),
              onError: (err) => setErrors(feedFormErrors(err)),
            });
          }}
        />
      </div>
    </section>
  );
}

/** The Edit form, in place of the row's cells. Sends only the fields that changed, so a rename
 *  alone runs no URL check (AF-8). */
function EditFeed({ feed, onDone }: { feed: Feed; onDone: () => void }) {
  const update = useUpdateFeed();
  const [errors, setErrors] = useState<FeedFormErrors>({});
  const [checking, setChecking] = useState(false);

  return (
    <FeedForm
      initial={{ name: feed.name, url: feed.url }}
      submitLabel="Save"
      pending={update.isPending}
      checking={checking}
      errors={errors}
      onCancel={onDone}
      onSubmit={({ name, url }) => {
        const changes: FeedChanges = {};
        if (name !== feed.name) changes.name = name;
        if (url !== feed.url) changes.url = url;
        if (Object.keys(changes).length === 0) {
          onDone();
          return;
        }
        setErrors({});
        setChecking(changes.url !== undefined);
        update.mutate(
          { id: feed.id, changes },
          { onSuccess: onDone, onError: (err) => setErrors(feedFormErrors(err)) },
        );
      }}
    />
  );
}

function EnabledToggle({ feed }: { feed: Feed }) {
  const mutation = useSetFeedEnabled();
  return (
    <input
      type="checkbox"
      aria-label={`Enabled for ${feed.name}`}
      checked={feed.enabled}
      disabled={mutation.isPending}
      onChange={(e) => mutation.mutate({ id: feed.id, enabled: e.target.checked })}
      className="size-4 disabled:opacity-50"
    />
  );
}

function FetchBadge({ status }: { status: "ok" | "failed" }) {
  const style = status === "ok" ? "bg-green-100 text-green-800" : "bg-red-100 text-red-800";
  return (
    <span className={`inline-block rounded px-2 py-0.5 text-xs font-medium ${style}`}>
      {status}
    </span>
  );
}

function LastFetch({ feed }: { feed: Feed }) {
  if (feed.last_fetched_at === null) {
    return <span className="text-muted-foreground">Never</span>;
  }
  return (
    <div>
      <div className="flex flex-wrap items-center gap-2">
        <time dateTime={feed.last_fetched_at} title={feed.last_fetched_at}>
          {formatRelativeDate(feed.last_fetched_at)}
        </time>
        {feed.last_fetch_status && <FetchBadge status={feed.last_fetch_status} />}
      </div>
      {feed.last_fetch_status === "failed" && feed.last_fetch_error && (
        <p className="mt-1 max-w-xs break-words text-xs text-red-600">{feed.last_fetch_error}</p>
      )}
    </div>
  );
}

function DeleteFeed({ feed }: { feed: Feed }) {
  const remove = useDeleteFeed();
  if (feed.story_count > 0) {
    const reasonId = `delete-reason-${feed.id}`;
    return (
      <div>
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled
          aria-label={`Delete ${feed.name}`}
          aria-describedby={reasonId}
        >
          Delete
        </Button>
        <p id={reasonId} className="mt-1 max-w-[12rem] text-xs text-muted-foreground">
          Has stories, so it cannot be deleted. Disable it instead.
        </p>
      </div>
    );
  }
  return (
    <ConfirmDialog
      trigger={
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={remove.isPending}
          aria-label={`Delete ${feed.name}`}
        >
          Delete
        </Button>
      }
      title={`Delete ${feed.name}?`}
      description="The feed is removed and no longer fetched. It has no stories, so nothing else changes."
      confirmLabel="Delete"
      onConfirm={() => remove.mutate({ id: feed.id, name: feed.name })}
    />
  );
}

function FeedRow({ feed }: { feed: Feed }) {
  const [editing, setEditing] = useState(false);

  if (editing) {
    return (
      <tr className="border-b align-top">
        <td colSpan={7} className="py-3">
          <EditFeed feed={feed} onDone={() => setEditing(false)} />
        </td>
      </tr>
    );
  }

  return (
    <tr className="border-b align-top">
      <td className="py-2 pr-4 font-medium">{feed.name}</td>
      <td className="max-w-xs break-all py-2 pr-4">{feed.url}</td>
      <td className="py-2 pr-4">
        <EnabledToggle feed={feed} />
      </td>
      <td className="py-2 pr-4">
        <LastFetch feed={feed} />
      </td>
      <td className="py-2 pr-4">
        {feed.last_succeeded_at === null ? (
          <span className="text-muted-foreground">Never</span>
        ) : (
          <time dateTime={feed.last_succeeded_at} title={feed.last_succeeded_at}>
            {formatRelativeDate(feed.last_succeeded_at)}
          </time>
        )}
      </td>
      <td className="py-2 pr-4 tabular-nums">{feed.story_count}</td>
      <td className="py-2">
        <div className="flex items-start gap-2">
          <Button
            type="button"
            size="sm"
            variant="outline"
            aria-label={`Edit ${feed.name}`}
            onClick={() => setEditing(true)}
          >
            Edit
          </Button>
          <DeleteFeed feed={feed} />
        </div>
      </td>
    </tr>
  );
}

export function AdminFeeds() {
  const { data: feeds, isLoading, isError, error } = useFeeds();

  return (
    <div className="mx-auto max-w-6xl p-8">
      <h1 className="text-2xl font-semibold">Feeds</h1>
      <p className="mt-1 text-sm text-muted-foreground">
        The trade feeds every feeds pass fetches. A disabled feed is not fetched, and its stories
        stay published. Saving a URL fetches it first, so a feed that cannot be read is refused.
      </p>

      <AddFeed />

      {isLoading && <p className="mt-6 text-muted-foreground">Loading feeds…</p>}

      {isError && (
        <p className="mt-6 text-red-600">
          Failed to load feeds{error instanceof Error ? `: ${error.message}` : ""}.
        </p>
      )}

      {feeds && feeds.length === 0 && <p className="mt-6 text-muted-foreground">No feeds yet.</p>}

      {feeds && feeds.length > 0 && (
        <table className="mt-6 w-full text-left text-sm">
          <thead>
            <tr className="border-b">
              <th className="py-2 pr-4 font-medium">Name</th>
              <th className="py-2 pr-4 font-medium">URL</th>
              <th className="py-2 pr-4 font-medium">Enabled</th>
              <th className="py-2 pr-4 font-medium">Last fetch</th>
              <th className="py-2 pr-4 font-medium">Last success</th>
              <th className="py-2 pr-4 font-medium">Stories</th>
              <th className="py-2 font-medium">
                <span className="sr-only">Actions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {feeds.map((feed) => (
              <FeedRow key={feed.id} feed={feed} />
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

export default AdminFeeds;
