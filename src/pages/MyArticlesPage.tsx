import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Archive, Clock, Edit3, FileText, History, Send } from 'lucide-react';

import { EmptyState, ErrorBanner, LoadingGrid } from '@/components';
import { useAuth } from '@/context/useAuth';
import { ApiError, articlesApi } from '@/lib/api';
import { formatDateTime, formatDisplayDate, formatStatusLabel } from '@/lib/format';
import type { ArticleStatus, ArticleSummary, WorkflowLog } from '@/types/api';

const STATUS_TABS: { label: string; value: ArticleStatus | 'all' }[] = [
  { label: 'All', value: 'all' },
  { label: 'Drafts', value: 'draft' },
  { label: 'Pending Review', value: 'pending_review' },
  { label: 'Editor Approved', value: 'editor_approved' },
  { label: 'Published', value: 'published' },
  { label: 'Needs Revision', value: 'rejected' },
  { label: 'Archived', value: 'archived' },
];

export function MyArticlesPage() {
  const { user, authLoading, isVolunteerPlus } = useAuth();
  const [statusFilter, setStatusFilter] = useState<ArticleStatus | 'all'>('all');
  const [articles, setArticles] = useState<ArticleSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [historyMap, setHistoryMap] = useState<Record<string, WorkflowLog[]>>({});
  const [rejectionReasons, setRejectionReasons] = useState<Record<string, string | null>>({});

  const loadArticles = useCallback(async () => {
    if (!user || !isVolunteerPlus) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const res = await articlesApi.myArticles({
        status: statusFilter === 'all' ? undefined : statusFilter,
        limit: 30,
      });
      setArticles(res.items);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to fetch your articles.');
    } finally {
      setLoading(false);
    }
  }, [user, isVolunteerPlus, statusFilter]);

  useEffect(() => {
    if (!authLoading) void loadArticles();
  }, [authLoading, loadArticles]);

  const handleSubmit = async (id: string) => {
    setBusyId(id);
    setError(null);
    try {
      await articlesApi.submit(id);
      await loadArticles();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to submit article.');
    } finally {
      setBusyId(null);
    }
  };

  const handleArchive = async (id: string) => {
    setBusyId(id);
    setError(null);
    try {
      await articlesApi.archive(id);
      await loadArticles();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to archive article.');
    } finally {
      setBusyId(null);
    }
  };

  const handleToggleHistory = async (article: ArticleSummary) => {
    if (historyMap[article.id]) {
      setHistoryMap((prev) => {
        const next = { ...prev };
        delete next[article.id];
        return next;
      });
      return;
    }
    try {
      const [hist, detail] = await Promise.all([
        articlesApi.workflow(article.id),
        article.status === 'rejected' ? articlesApi.getById(article.id) : Promise.resolve(null),
      ]);
      setHistoryMap((prev) => ({ ...prev, [article.id]: hist.logs }));
      if (detail) {
        setRejectionReasons((prev) => ({ ...prev, [article.id]: detail.rejection_reason }));
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to load workflow history.');
    }
  };

  if (!authLoading && (!user || !isVolunteerPlus)) {
    return (
      <div className="simple-page">
        <EmptyState
          title={user ? 'Volunteer role required' : 'Sign in to view your articles'}
          text="Manage drafts, revisions, and published stories submitted by your account."
          actionLabel={user ? 'Back to Home' : 'Sign in'}
          actionTo={user ? '/' : '/login'}
        />
      </div>
    );
  }

  return (
    <div className="simple-page">
      <div className="page-heading">
        <div>
          <span className="page-eyebrow">
            <FileText size={14} /> Author Workspace
          </span>
          <h1>My Articles</h1>
        </div>
        <Link to="/write" className="primary-btn btn-sm">
          New Article
        </Link>
      </div>

      <div className="tab-strip" role="tablist" aria-label="Filter by workflow status">
        {STATUS_TABS.map((tab) => (
          <button
            key={tab.value}
            type="button"
            role="tab"
            aria-selected={statusFilter === tab.value}
            className={`category-pill ${statusFilter === tab.value ? 'is-active' : ''}`}
            onClick={() => setStatusFilter(tab.value)}
          >
            {tab.label}
          </button>
        ))}
      </div>

      {error && <ErrorBanner message={error} onRetry={() => void loadArticles()} />}

      {loading ? (
        <LoadingGrid count={3} />
      ) : articles.length === 0 ? (
        <EmptyState
          title="No articles in this status"
          text="Start writing a new story or switch filter tabs above."
          actionLabel="Write Article"
          actionTo="/write"
        />
      ) : (
        <div className="admin-card">
          {articles.map((art) => {
            const canEditOrSubmit = art.status === 'draft' || art.status === 'rejected';
            const logs = historyMap[art.id];
            const rejReason = rejectionReasons[art.id];
            return (
              <div className="workflow-row" key={art.id}>
                <div className="workflow-row-main">
                  <div className="badge-row">
                    <span className={`status-pill status-${art.status}`}>
                      {formatStatusLabel(art.status)}
                    </span>
                    <span className="muted-note">
                      {art.category.name} · {art.district.name}
                    </span>
                    <span className="muted-note">
                      <Clock size={12} /> {formatDisplayDate(art.updated_at)}
                    </span>
                  </div>
                  <Link
                    to={art.status === 'published' ? `/article/${art.slug}` : `/article/${art.id}`}
                    className="workflow-title"
                  >
                    {art.title}
                  </Link>
                  <p className="muted-note">{art.description}</p>
                  {rejReason && (
                    <p className="inline-error">Rejection reason: {rejReason}</p>
                  )}
                </div>

                <div className="workflow-row-actions">
                  {canEditOrSubmit && (
                    <>
                      <Link to={`/write?edit=${art.id}`} className="outline-btn btn-sm">
                        <Edit3 size={13} /> Edit
                      </Link>
                      <button
                        type="button"
                        className="primary-btn btn-sm"
                        disabled={busyId === art.id}
                        onClick={() => void handleSubmit(art.id)}
                      >
                        <Send size={13} /> Submit
                      </button>
                    </>
                  )}
                  <button
                    type="button"
                    className="outline-btn btn-sm"
                    onClick={() => void handleToggleHistory(art)}
                  >
                    <History size={13} /> History
                  </button>
                  {art.status !== 'archived' && (
                    <button
                      type="button"
                      className="outline-btn btn-sm"
                      disabled={busyId === art.id}
                      onClick={() => void handleArchive(art.id)}
                    >
                      <Archive size={13} /> Archive
                    </button>
                  )}
                </div>

                {logs && (
                  <div className="workflow-history-box">
                    {logs.map((entry) => (
                      <div className="history-entry" key={entry.id}>
                        <strong>{entry.action}</strong>
                        <span>
                          by {entry.actor.full_name} ({entry.actor.role}) ·{' '}
                          {formatDateTime(entry.created_at)}
                        </span>
                        {entry.note && <small>{entry.note}</small>}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
