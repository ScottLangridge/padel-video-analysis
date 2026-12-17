// Shared pieces of the keyboard shortcut handlers (viewer/keyboard.js, views/replay.js,
// views/review.js). Each handler keeps its own routing: the Viewer's is global and checks for an
// active Viewer tab; Replay's and Review's are added on mount and removed on unmount.
import { isTyping } from "./dom.js";

/** A modifier is held or the focus is in a text field: shortcuts stay quiet. */
export const ignoreKey = (e) => e.ctrlKey || e.metaKey || e.altKey || isTyping(e.target);

/** The key as the shortcut tables name it: one character in lower case, else e.key ("ArrowLeft"). */
export const keyName = (e) => (e.key.length === 1 ? e.key.toLowerCase() : e.key);

/** Run a shortcut's action: no default action, and a focused button is blurred first (it would
 *  also "click" on space, so space means play / pause). */
export function runShortcut(e, fn) {
  e.preventDefault();
  if (document.activeElement?.tagName === "BUTTON") document.activeElement.blur();
  fn();
}
