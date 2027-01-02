// A box for a code that is read off a bag, a label or a screen (a lot number, a tank's code): core/widgets.py CodeInput and
// every box in capitals. A scanner types the code and presses Enter; in a form Enter saves, so half a delivery was sent with
// the first lot. Here Enter goes to the next box, as Tab does; the last box of the form keeps it. Written once for the boxes of
// the server and of the islands: it listens on the document.
const CODES = 'input[data-code], input[data-uppercase]';
const NEXT = 'input:not([type="hidden"], [disabled], [readonly]), select:not([disabled]), textarea:not([disabled])';

export function initCodeBoxes(): void {
  document.addEventListener('keydown', (event) => {
    const box = event.target;
    if (event.key !== 'Enter' || event.isComposing || !(box instanceof HTMLInputElement) || !box.matches(CODES) || !box.form) return;
    const boxes = [...box.form.querySelectorAll<HTMLElement>(NEXT)].filter((each) => each.checkVisibility());
    const next = boxes[boxes.indexOf(box) + 1];
    if (!next) return;
    event.preventDefault();
    next.focus();
  });
}
