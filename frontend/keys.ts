// The keyboard of a phone over a form. It covers the foot of the window and the page does not hear of it: what is fixed or
// sticky at the foot (a form's buttons, static/css/ds.css .ui-form-bar) would lie under it. The window that is left is the
// browser's visual viewport; what the keyboard takes is said to the style sheets as --keys-h on <html>, with data-keys while it
// is open. The box being typed in is then brought above the buttons, if it is not in sight. A page zoomed by hand
// (visualViewport.scale) changes the same figures without a keyboard: then nothing is said.
const OPEN = 120;            // px: less is a browser's own bar sliding away

export function covered(view: { height: number; offsetTop: number; scale: number }, height: number): number {
  const keys = view.scale > 1.05 ? 0 : Math.round(height - view.height - view.offsetTop);
  return keys >= OPEN ? keys : 0;
}

/** How far the page has to go for the box to stand between the top bar and the form's buttons; 0 when it does. */
export function hidden(box: { top: number; bottom: number }, top: number, foot: number): number {
  if (box.bottom > foot) return Math.min(box.bottom - foot, box.top - top);
  return box.top < top ? box.top - top : 0;
}

export function initKeys(view: VisualViewport | null = window.visualViewport): void {
  if (!view) return;
  const root = document.documentElement;
  let was = 0;
  const look = () => {
    const keys = covered(view, window.innerHeight);
    if (keys === was) return;
    root.style.setProperty('--keys-h', `${keys}px`);
    root.toggleAttribute('data-keys', keys > 0);
    was = keys;
    const box = document.activeElement;
    if (!keys || !(box instanceof HTMLElement) || !box.matches('input, select, textarea')) return;
    const bar = box.closest('form')?.querySelector('.ui-form-bar, .form-actions');
    const top = document.querySelector('.ui-topbar')?.getBoundingClientRect().bottom ?? 0;
    const foot = bar ? Math.min(bar.getBoundingClientRect().top, window.innerHeight - keys) : window.innerHeight - keys;
    const away = hidden(box.getBoundingClientRect(), Math.max(top, 0) + 8, foot - 8);
    if (away) window.scrollBy({ top: away, behavior: 'instant' });
  };
  view.addEventListener('resize', look);
  look();
}
