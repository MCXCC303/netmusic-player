import type { ReactNode } from 'react';

interface EmptyStateProps {
  index?: string;
  icon?: ReactNode;
  title: string;
  body: string;
  action?: ReactNode;
  testId?: string;
  tone?: 'default' | 'error';
}

export function EmptyState({ index, icon, title, body, action, testId, tone = 'default' }: EmptyStateProps) {
  return (
    <div className={'empty' + (tone === 'error' ? ' empty--error' : '')} data-testid={testId}>
      {index ? <span className="empty__index" aria-hidden="true">{index}</span> : null}
      {icon ? <div className="empty__icon" aria-hidden="true">{icon}</div> : null}
      <h3 className="empty__title">{title}</h3>
      <p className="empty__body">{body}</p>
      {action ? <div className="empty__action">{action}</div> : null}
    </div>
  );
}
