// Organisation chart in the new look (hr.views.organisation_chart behind ?ui=next, mounted by frontend/islands/org-chart.tsx):
// the summary, the Print button, the cue for a wide chart and the tree (ui/OrgTree.tsx), or the empty state. The server
// words every box (hr.views._org_props).
import { useId } from 'react';

import { Button, EmptyState, OrgTree, type OrgNode } from '../ui/index.js';

export interface OrgChartProps {
  summary: string;
  /** the people the viewer reaches who are placed in no department, so are in no box, and where they are listed */
  unplaced?: { text: string; link: { href: string; label: string } } | null;
  print: string;
  cue: string;
  label: string;
  nodes: OrgNode[];
  empty: { title: string; text: string } | null;
}

export function OrgChart({ summary, unplaced, print, cue, label, nodes, empty }: OrgChartProps) {
  const id = useId();
  return (
    <>
      <div className="ui-toolbar">
        <p className="ui-cell-sub" id={`${id}-summary`}>{summary}{unplaced ? <> {unplaced.text} <a href={unplaced.link.href}>{unplaced.link.label}</a></> : null}</p>
        <Button icon="printer" onPress={() => window.print()}>{print}</Button>
      </div>
      {empty ? <EmptyState title={empty.title}>{empty.text}</EmptyState> : (
        <>
          <p className="ui-cell-sub ui-scroll-cue" id={`${id}-cue`}>{cue}</p>
          <OrgTree label={label} describedBy={`${id}-summary ${id}-cue`} nodes={nodes} />
        </>
      )}
    </>
  );
}
