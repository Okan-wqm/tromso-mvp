// A part's heading, at the level where it stands: an island's page has its name as the h1, so a part's is an h2, and one
// inside a plate that has a title (Plate.tsx, an h2) an h3. Written as an h3 everywhere it skipped a level, and whoever moves
// by headings heard a part was missing. How it looks is its class's or its parent's, never its level's (static/css/ds.css).
// An island is never drawn in a dialog (core/dialogs.py opens it as a page), so the page's h1 is always above it.
// The templates' is {% heading %} (core/templatetags/headings.py).
import { createContext, useContext, type ReactNode } from 'react';

const Level = createContext<2 | 3>(2);

/** What stands in it is a part of a part: its headings are one level down. */
export function Within({ children }: { children: ReactNode }) {
  return <Level.Provider value={3}>{children}</Level.Provider>;
}

export function Heading({ className, children }: { className?: string; children: ReactNode }) {
  const Tag = useContext(Level) === 2 ? 'h2' : 'h3';
  return <Tag className={className}>{children}</Tag>;
}
