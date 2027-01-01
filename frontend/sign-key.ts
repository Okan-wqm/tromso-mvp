// The ± button of a number box that takes a value below 0 (core/numbers.py SIGN: input[data-sign], the attribute is the
// button's spoken name in the page's language). The decimal keypad of a telephone is the right one with wet hands, and it may
// have no minus (the iPhone's has none): the button changes the sign of what is typed, or puts the minus in an empty box. It
// is drawn beside the box wherever the box is, and shown on a touch screen only (static/css/ds.css, .ui-sign). The boxes the
// server draws get it here (the forms of both looks, the rounds, a row added later); an island's Field draws it itself and
// presses the same function.

/** `typed` with the other sign: 1,5 is -1,5, -1,5 (or −1,5, as the pages print it) is 1,5, nothing is a minus. */
export function otherSign(typed: string): string {
  const text = typed.trim();
  return /^[-−]/.test(text) ? text.slice(1).trimStart() : `-${text.replace(/^\+\s*/, '')}`;
}

/** The button pressed: the box holds the other sign, as if it had been typed there, and keeps the focus with its keypad open. */
export function changeSign(box: HTMLInputElement): void {
  if (box.disabled || box.readOnly) return;
  box.focus();
  box.value = otherSign(box.value);
  box.setSelectionRange(box.value.length, box.value.length);
  box.dispatchEvent(new InputEvent('input', { bubbles: true }));
}

/** A press on the button never takes the focus from the box: the keypad would close under the finger. */
export const keepFocus = (event: { preventDefault(): void }): void => event.preventDefault();

export function initSignKeys(root: ParentNode): void {
  for (const box of root.querySelectorAll<HTMLInputElement>('input[data-sign]')) {
    if (box.closest('.ui-sign')) continue;
    const holder = document.createElement('span');
    holder.className = 'ui-sign';
    box.replaceWith(holder);
    const key = document.createElement('button');
    key.type = 'button';
    key.className = 'ui-sign-key';
    key.tabIndex = -1;                                     // a keyboard has its own minus
    key.textContent = '±';
    key.setAttribute('aria-label', box.dataset.sign ?? '');
    key.addEventListener('mousedown', keepFocus);
    key.addEventListener('click', () => changeSign(box));
    holder.append(box, key);
  }
}
