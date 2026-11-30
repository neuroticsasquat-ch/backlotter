import * as Dialog from "@radix-ui/react-dialog";
import { useState, type ReactNode } from "react";

/**
 * A minimal confirm built on Radix Dialog: renders `trigger`; opening shows `title` +
 * `description` with Cancel / Confirm. `onConfirm` fires on Confirm and the dialog closes.
 *
 * `children` sit between the description and the buttons, inside a form, so a field there
 * (the delete-account password, AM-20) submits on Enter and its `required` holds Confirm back.
 * Such a dialog passes `onConfirmAsync` instead of `onConfirm`: the dialog stays open until it
 * settles and closes only when it answers `true`, so a refusal can be shown in `children`;
 * `onOpenChange` lets the caller reset that field on Cancel. A plain `onConfirm` closes the
 * dialog at once, whatever it starts.
 */
export function ConfirmDialog({
  trigger,
  title,
  description,
  confirmLabel = "Confirm",
  confirmDisabled = false,
  onConfirm,
  onConfirmAsync,
  onOpenChange,
  children,
}: {
  trigger: ReactNode;
  title: string;
  description: string;
  confirmLabel?: string;
  confirmDisabled?: boolean;
  onConfirm?: () => void;
  onConfirmAsync?: () => Promise<boolean>;
  onOpenChange?: (open: boolean) => void;
  children?: ReactNode;
}) {
  const [open, setOpen] = useState(false);

  function changeOpen(next: boolean) {
    setOpen(next);
    onOpenChange?.(next);
  }

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (onConfirmAsync) {
      if (await onConfirmAsync()) changeOpen(false);
      return;
    }
    onConfirm?.();
    changeOpen(false);
  }

  return (
    <Dialog.Root open={open} onOpenChange={changeOpen}>
      <Dialog.Trigger asChild>{trigger}</Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 bg-black/50" />
        <Dialog.Content className="fixed left-1/2 top-1/2 w-[90vw] max-w-sm -translate-x-1/2 -translate-y-1/2 rounded-lg border border-border bg-background p-4 shadow-lg">
          <form onSubmit={onSubmit}>
            <Dialog.Title className="text-sm font-semibold text-foreground">{title}</Dialog.Title>
            <Dialog.Description className="mt-1 text-xs text-muted-foreground">
              {description}
            </Dialog.Description>
            {children}
            <div className="mt-4 flex justify-end gap-2">
              <Dialog.Close type="button" className="rounded border border-border px-3 py-1 text-xs">
                Cancel
              </Dialog.Close>
              <button
                type="submit"
                disabled={confirmDisabled}
                className="rounded bg-red-600 px-3 py-1 text-xs font-medium text-white hover:bg-red-700 disabled:opacity-50"
              >
                {confirmLabel}
              </button>
            </div>
          </form>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
