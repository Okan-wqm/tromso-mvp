// The paper's own line (templates/_paper_line.html: whose figures, when the page was drawn, who printed it) at the foot of
// every sheet, beside the sheet's number: the third sheet of a list alone in a folder says how old it is too. CSS draws it in
// the page's margin (static/css/ds.css, @page) from a custom property; a browser without margin boxes prints the line at the
// head of the first sheet alone.
export function bindPaper(): void {
  const words = document.querySelector('[data-paper-line]')?.textContent?.replace(/\s+/g, ' ').trim();
  if (words) document.documentElement.style.setProperty('--paper-line', JSON.stringify(words));
}
