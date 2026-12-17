import { Toaster } from "sonner";

/** The toasts, at the bottom centre, for both layouts. Their distance from the bottom is
 *  `--toast-bottom` (`globals.css`), which lifts them above the bottom bar on a page that has one
 *  (NEU-3079, D-7) and is sonner's own default everywhere else. */
export function SiteToaster() {
  return (
    <Toaster
      position="bottom-center"
      richColors
      closeButton
      offset={{ bottom: "var(--toast-bottom, 24px)" }}
      mobileOffset={{ bottom: "var(--toast-bottom, 16px)" }}
    />
  );
}
