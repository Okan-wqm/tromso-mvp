import type { ReactNode } from 'react';

import { pieces } from '../../whole.js';

/** Words in which a code and a figure with its unit stay on one line (frontend/whole.ts). */
export function Whole({ children }: { children: ReactNode }) {
  if (typeof children !== 'string') return <>{children}</>;
  const parts = pieces(children);
  return <>{parts.length === 1 ? children : parts.map((part, at) => (at % 2 ? <span key={at} className="ui-whole">{part}</span> : part))}</>;
}
