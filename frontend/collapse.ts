// A part of the menu that folds (<details class="rail-collapse" data-collapse="<key>">: Feeding, Team, Setup). The server draws
// it open or folded, as the person left it (core/navigation.py `folds_left`): what they open or fold is kept in a cookie, so the
// next page comes as they left it and nothing moves once it is there. The part that holds the page they are on is always
// drawn open; folding it there is for that page alone.
export const COOKIE = 'menu';
const YEAR = 60 * 60 * 24 * 365;

/** The cookie's text with `key` left open or folded: "production-setup:o|production-feeding:c". */
export function left(kept: string, key: string, open: boolean): string {
  const others = kept.split('|').filter((each) => each !== '' && !each.startsWith(`${key}:`));
  return [...others, `${key}:${open ? 'o' : 'c'}`].join('|');
}

/** A cookie's text, out of document.cookie. */
export function cookie(all: string, name: string): string {
  return all.split('; ').find((each) => each.startsWith(`${name}=`))?.slice(name.length + 1) ?? '';
}

/** Keeps what the person opens and folds in `root`. */
export function bindCollapses(root: ParentNode, doc: Document = document): void {
  for (const part of root.querySelectorAll<HTMLDetailsElement>('details.rail-collapse[data-collapse]')) {
    if (part.hasAttribute('data-current')) continue;
    // the heading's press (a key's too), not the element's `toggle`: that one also comes for a part drawn open
    part.querySelector('summary')?.addEventListener('click', () => {
      const secure = doc.location.protocol === 'https:' ? '; Secure' : '';
      doc.cookie = `${COOKIE}=${left(cookie(doc.cookie, COOKIE), part.dataset.collapse ?? '', !part.open)}; Path=/; Max-Age=${YEAR}; SameSite=Lax${secure}`;
    });
  }
}
