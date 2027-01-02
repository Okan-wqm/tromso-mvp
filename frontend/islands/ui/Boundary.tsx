// One boundary of what may fail to be drawn (a row its component cannot read, a chart whose file did not come): what stands in
// it goes, what stands around it stays, and the island says so in the words the server wrote beside it (templates/ui/_lost.html,
// core/templatetags/assets.py), with the way to try again. `mount` puts one around every island.
import { Component, createContext, type ReactNode } from 'react';

/** The element the island is drawn in: what failed is marked on it (`data-failed`), and static/css/ds.css shows the words. */
export const IslandRoot = createContext<HTMLElement | null>(null);

export class Boundary extends Component<{ children: ReactNode }, { broken: boolean }> {
  static override contextType = IslandRoot;
  declare context: HTMLElement | null;
  override state = { broken: false };

  static getDerivedStateFromError(): { broken: boolean } {
    return { broken: true };
  }

  override componentDidCatch(): void {
    if (this.context) this.context.dataset.failed = '';
  }

  override render(): ReactNode {
    return this.state.broken ? null : this.props.children;
  }
}
