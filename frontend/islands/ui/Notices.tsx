// What needs a person today, over a page's work (core.listprops.over; templates/ui/_notices.html draws the same on the
// server): worst first, two lines in sight and every critical one, the others behind "3 more warnings" in the same place with
// the worst of their tones. One notice is one sentence and the links that lead to doing something about it; what it is about
// stands behind "Which (2)" in it. Nothing is left out, and paper has all of it.
import { Icon } from './Icon.js';

export interface ListLink { href: string; label: string }
export interface PageNotice {
  key: string;
  tone: 'critical' | 'warning';
  text: string;
  links?: ListLink[];
  /** what it is about, a line each (with its own page, where it has one), and a further sentence, behind a button of this name */
  which?: { label: string; items: { text: string; href: string | null }[]; text: string } | null;
}
export interface NoticesProps { notices: PageNotice[]; more?: { after: number; tone: 'critical' | 'warning'; label: string } | null | undefined }

const GLYPH = { critical: 'octagon', warning: 'alert' } as const;

function One({ notice }: { notice: PageNotice }) {
  return (
    <div className="ui-notice" data-notice={notice.key} data-tone={notice.tone} role={notice.tone === 'critical' ? 'alert' : 'status'}>
      <Icon name={GLYPH[notice.tone]} />
      <div className="ui-notice-body">
        <span className="ui-notice-said">
          {notice.text}
          {notice.links?.map((link, at) => <span key={link.href + link.label}>{at ? ' · ' : ' '}<a href={link.href}>{link.label}</a></span>)}
        </span>
        {notice.which ? (
          <details className="ui-notice-which">
            <summary>{notice.which.label}</summary>
            {notice.which.text ? <p>{notice.which.text}</p> : null}
            {notice.which.items.length ? <ul className="ui-notice-items">{notice.which.items.map((item) => <li key={item.text}>{item.href ? <a href={item.href}>{item.text}</a> : item.text}</li>)}</ul> : null}
          </details>
        ) : null}
      </div>
    </div>
  );
}

export function Notices({ notices, more }: NoticesProps) {
  if (!notices.length) return null;
  const behind = more ? notices.slice(more.after) : [];
  return (
    <div className="ui-notices">
      {(more ? notices.slice(0, more.after) : notices).map((notice) => <One key={notice.key} notice={notice} />)}
      {more ? (
        <details className="ui-notices-more" data-tone={more.tone}>
          <summary><Icon name={GLYPH[more.tone]} />{more.label}</summary>
          <div className="ui-notices">{behind.map((notice) => <One key={notice.key} notice={notice} />)}</div>
        </details>
      ) : null}
    </div>
  );
}
