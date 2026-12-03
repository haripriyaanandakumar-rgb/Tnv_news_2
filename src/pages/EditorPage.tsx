import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { Link } from 'react-router-dom';
import { CheckCircle2, Eye, Flag, Megaphone, ShieldCheck, XCircle } from 'lucide-react';

import { EmptyState, ErrorBanner, LoadingGrid } from '@/components';
import { useAuth } from '@/context/useAuth';
import { useTaxonomy } from '@/context/useTaxonomy';
import { ApiError, articlesApi, breakingNewsApi, editorApi, reportsApi } from '@/lib/api';
import { formatDateTime, formatDisplayDate, formatStatusLabel } from '@/lib/format';
import type {
  ArticleDetail,
  ArticleSummary,
  BreakingNewsItem,
  ReportItem,
  ReportModerationAction,
} from '@/types/api';

export function EditorPage() {
  const { user, authLoading, isEditorPlus, isAdminPlus } = useAuth();
  const { districts } = useTaxonomy();

  const [pending, setPending] = useState<ArticleSummary[]>([]);
  const [breakingItems, setBreakingItems] = useState<BreakingNewsItem[]>([]);
  const [reports, setReports] = useState<ReportItem[]>([]);
  const [districtFilter, setDistrictFilter] = useState('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const [previewArticle, setPreviewArticle] = useState<ArticleDetail | null>(null);
  const [remarksMap, setRemarksMap] = useState<Record<string, string>>({});
  const [rejectingId, setRejectingId] = useState<string | null>(null);
  const [rejectReason, setRejectReason] = useState('');

  // Report resolution state
  const [resolvingReportId, setResolvingReportId] = useState<string | null>(null);
  const [reportDecision, setReportDecision] = useState<'resolved' | 'dismissed'>('resolved');
  const [reportAction, setReportAction] = useState<ReportModerationAction>('none');
  const [reportNote, setReportNote] = useState('');

  // Breaking news quick publisher
  const [brkHeadline, setBrkHeadline] = useState('');
  const [brkDistrictId, setBrkDistrictId] = useState('');
  const [brkBusy, setBrkBusy] = useState(false);

  const loadPending = useCallback(async () => {
    if (!user || !isEditorPlus) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const distParam = districtFilter ? Number(districtFilter) : undefined;
      const [pendingRes, brkRes, reportsRes] = await Promise.all([
        editorApi.listPending({
          district_id: distParam,
          limit: 30,
        }),
        breakingNewsApi.list({ district_id: distParam, include_inactive: true }),
        reportsApi.list({ district_id: distParam, limit: 25 }),
      ]);
      setPending(pendingRes.items);
      setBreakingItems(brkRes.items);
      setReports(reportsRes.items);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to load editorial queue.');
    } finally {
      setLoading(false);
    }
  }, [user, isEditorPlus, districtFilter]);

  useEffect(() => {
    if (!authLoading) void loadPending();
  }, [authLoading, loadPending]);

  if (!authLoading && (!user || !isEditorPlus)) {
    return (
      <div className="simple-page">
        <EmptyState
          title="Editorial access required"
          text="Only assigned District Editors and Administrators can review pending submissions."
          actionLabel={user ? 'Back to Home' : 'Sign in'}
          actionTo={user ? '/' : '/login'}
        />
      </div>
    );
  }

  const assignedDistricts = isAdminPlus
    ? districts
    : districts.filter((d) => user?.assigned_district_ids.includes(d.id));

  const handlePreview = async (id: string) => {
    if (previewArticle?.id === id) {
      setPreviewArticle(null);
      return;
    }
    try {
      const full = await articlesApi.getById(id);
      setPreviewArticle(full);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to load article body.');
    }
  };

  const handleApprove = async (id: string) => {
    setBusyId(id);
    setError(null);
    setNotice(null);
    try {
      await editorApi.approve(id, remarksMap[id]);
      setNotice('Article approved and forwarded to the Admin publication queue.');
      if (previewArticle?.id === id) setPreviewArticle(null);
      await loadPending();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to approve article.');
    } finally {
      setBusyId(null);
    }
  };

  const handleReject = async (id: string) => {
    if (rejectReason.trim().length < 10) {
      setError('Rejection reason must be at least 10 characters.');
      return;
    }
    setBusyId(id);
    setError(null);
    setNotice(null);
    try {
      await editorApi.reject(id, rejectReason.trim());
      setNotice('Article returned to the author with editorial feedback.');
      setRejectingId(null);
      setRejectReason('');
      if (previewArticle?.id === id) setPreviewArticle(null);
      await loadPending();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to reject article.');
    } finally {
      setBusyId(null);
    }
  };

  const handleCreateBreaking = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setNotice(null);
    if (!isAdminPlus && !brkDistrictId) {
      setError('Editors must select an assigned district for breaking news alerts.');
      return;
    }
    setBrkBusy(true);
    try {
      await breakingNewsApi.create({
        headline: brkHeadline.trim(),
        district_id: brkDistrictId ? Number(brkDistrictId) : null,
        is_active: true,
      });
      setBrkHeadline('');
      setNotice('Breaking news alert published and eligible subscribers notified.');
      await loadPending();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to publish breaking news.');
    } finally {
      setBrkBusy(false);
    }
  };

  const handleToggleBreaking = async (item: BreakingNewsItem) => {
    setBusyId(item.id);
    setError(null);
    setNotice(null);
    try {
      const nextActive = !item.is_active;
      await breakingNewsApi.update(item.id, { is_active: nextActive });
      setNotice(nextActive ? 'Breaking alert reactivated.' : 'Breaking alert deactivated.');
      await loadPending();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to update breaking alert.');
    } finally {
      setBusyId(null);
    }
  };

  const handleReviewReport = async (reportId: string) => {
    setBusyId(reportId);
    setError(null);
    try {
      await reportsApi.review(reportId);
      setNotice('Moderation report moved to Under Review.');
      await loadPending();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to review report.');
    } finally {
      setBusyId(null);
    }
  };

  const handleResolveReport = async (reportId: string) => {
    if (reportNote.trim().length < 5) {
      setError('Resolution note must be at least 5 characters.');
      return;
    }
    setBusyId(reportId);
    setError(null);
    try {
      await reportsApi.resolve(reportId, {
        decision: reportDecision,
        resolution_note: reportNote.trim(),
        action: reportDecision === 'resolved' ? reportAction : 'none',
      });
      setResolvingReportId(null);
      setReportNote('');
      setReportAction('none');
      setNotice(`Report ${reportDecision}.`);
      await loadPending();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to resolve report.');
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="simple-page">
      <div className="page-heading">
        <div>
          <span className="page-eyebrow">
            <ShieldCheck size={14} /> Stage 2 Editorial Review
          </span>
          <h1>Editorial Desk</h1>
        </div>
        <div className="heading-controls">
          <select
            aria-label="Filter pending articles by district"
            value={districtFilter}
            onChange={(e) => setDistrictFilter(e.target.value)}
            className="inline-select"
          >
            <option value="">
              {isAdminPlus ? 'All 38 Districts' : `Assigned Districts (${assignedDistricts.length})`}
            </option>
            {assignedDistricts.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name}
              </option>
            ))}
          </select>
        </div>
      </div>

      {!isAdminPlus && assignedDistricts.length === 0 && (
        <ErrorBanner message="No Tamil Nadu districts are currently assigned to your editor account. Contact an administrator." />
      )}
      {error && <ErrorBanner message={error} onRetry={() => void loadPending()} />}
      {notice && (
        <div className="success-banner" role="status" aria-live="polite">
          {notice}
        </div>
      )}

      {loading ? (
        <LoadingGrid count={3} />
      ) : pending.length === 0 ? (
        <EmptyState
          title="Editorial queue is clear"
          text="There are no pending articles awaiting review in your assigned districts right now."
        />
      ) : (
        <div className="admin-card">
          <h2>Pending Submissions ({pending.length})</h2>
          {pending.map((item) => (
            <div className="workflow-row" key={item.id}>
              <div className="workflow-row-main">
                <div className="badge-row">
                  <span className="category-pill">{item.category.name}</span>
                  <span className="district-pill">{item.district.name}</span>
                  <span className="muted-note">
                    By {item.author.full_name} · {formatDisplayDate(item.updated_at)}
                  </span>
                </div>
                <strong className="workflow-title">{item.title}</strong>
                <p className="muted-note">{item.description}</p>
              </div>

              <div className="workflow-row-actions">
                <button
                  type="button"
                  className="outline-btn btn-sm"
                  onClick={() => void handlePreview(item.id)}
                >
                  <Eye size={13} /> {previewArticle?.id === item.id ? 'Hide' : 'Preview'}
                </button>
                <button
                  type="button"
                  className="primary-btn btn-sm"
                  disabled={busyId === item.id || item.author.id === user?.id}
                  title={
                    item.author.id === user?.id
                      ? 'Authors cannot approve their own articles'
                      : 'Approve for admin publication'
                  }
                  onClick={() => void handleApprove(item.id)}
                >
                  <CheckCircle2 size={13} /> Approve
                </button>
                <button
                  type="button"
                  className="outline-btn btn-sm danger-outline"
                  disabled={busyId === item.id || item.author.id === user?.id}
                  onClick={() => {
                    setRejectingId(rejectingId === item.id ? null : item.id);
                    setRejectReason('');
                  }}
                >
                  <XCircle size={13} /> Reject
                </button>
              </div>

              <div className="inline-remarks">
                <input
                  type="text"
                  placeholder="Optional approval remarks..."
                  value={remarksMap[item.id] || ''}
                  onChange={(e) =>
                    setRemarksMap((prev) => ({ ...prev, [item.id]: e.target.value }))
                  }
                />
              </div>

              {rejectingId === item.id && (
                <div className="reject-box">
                  <textarea
                    rows={2}
                    placeholder="Enter mandatory revision feedback (min 10 characters)..."
                    value={rejectReason}
                    onChange={(e) => setRejectReason(e.target.value)}
                  />
                  <button
                    type="button"
                    className="primary-btn btn-sm"
                    disabled={busyId === item.id}
                    onClick={() => void handleReject(item.id)}
                  >
                    Confirm Rejection
                  </button>
                </div>
              )}

              {previewArticle?.id === item.id && (
                <div className="preview-drawer">
                  <p className="preview-body">{previewArticle.content}</p>
                </div>
              )}
            </div>
          ))}
        </div>
      )}

      <div className="admin-card">
        <h2>
          <Megaphone size={17} /> Post Breaking News Ticker Alert
        </h2>
        <form className="compact-form" onSubmit={(e) => void handleCreateBreaking(e)}>
          <input
            type="text"
            required
            minLength={8}
            maxLength={240}
            value={brkHeadline}
            onChange={(e) => setBrkHeadline(e.target.value)}
            placeholder="Urgent district headline (min 8 chars)..."
          />
          <select
            value={brkDistrictId}
            required={!isAdminPlus}
            onChange={(e) => setBrkDistrictId(e.target.value)}
          >
            {isAdminPlus ? (
              <option value="">Statewide (All Tamil Nadu)</option>
            ) : (
              <option value="" disabled>
                Select assigned district
              </option>
            )}
            {assignedDistricts.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name}
              </option>
            ))}
          </select>
          <button type="submit" className="primary-btn btn-sm" disabled={brkBusy}>
            {brkBusy ? 'Posting...' : 'Publish Alert'}
          </button>
        </form>

        {breakingItems.length > 0 && (
          <div>
            {breakingItems.map((b) => (
              <div className="queue-item" key={b.id}>
                <span>{b.is_active ? '!' : '•'}</span>
                <div>
                  <div className="badge-row">
                    <span className={`status-pill ${b.is_active ? 'status-published' : 'status-rejected'}`}>
                      {b.is_active ? 'Active' : 'Inactive'}
                    </span>
                    <small className="muted-note">
                      {b.district ? b.district.name : 'Statewide'} · {formatDisplayDate(b.created_at)}
                    </small>
                  </div>
                  <strong>{b.headline}</strong>
                </div>
                <button
                  type="button"
                  className={b.is_active ? 'outline-btn btn-sm' : 'primary-btn btn-sm'}
                  disabled={busyId === b.id}
                  onClick={() => void handleToggleBreaking(b)}
                >
                  {b.is_active ? 'Deactivate' : 'Reactivate'}
                </button>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="admin-card">
        <h2>
          <Flag size={17} /> District Moderation Reports ({reports.filter((r) => r.status === 'open' || r.status === 'under_review').length} active)
        </h2>
        {reports.length === 0 ? (
          <p className="muted-note">No moderation reports in your assigned districts.</p>
        ) : (
          reports.map((r) => {
            const isClosed = r.status === 'resolved' || r.status === 'dismissed';
            return (
              <div className="workflow-row" key={r.id}>
                <div className="workflow-row-main">
                  <div className="badge-row">
                    <span className="status-pill">{formatStatusLabel(r.status)}</span>
                    <span className="category-pill">{r.target_type}</span>
                    {r.target.district_name && <span className="district-pill">{r.target.district_name}</span>}
                    <small className="muted-note">
                      {r.reporter.full_name} · {formatDateTime(r.created_at)}
                    </small>
                  </div>
                  <strong className="workflow-title">Reason: {r.reason}</strong>
                  {r.details && <p className="muted-note">{r.details}</p>}
                  {r.target.article_slug && (
                    <small>
                      Article: <Link to={`/article/${r.target.article_slug}`}>{r.target.article_title}</Link>
                    </small>
                  )}
                  {r.target_type === 'comment' && r.target.comment_content && (
                    <small className="muted-note">Comment: {r.target.comment_content}</small>
                  )}
                  {r.resolution_note && (
                    <small className="muted-note">Resolution: {r.resolution_note}</small>
                  )}
                </div>

                {!isClosed && (
                  <div className="workflow-row-actions">
                    {r.status === 'open' && (
                      <button
                        type="button"
                        className="outline-btn btn-sm"
                        disabled={busyId === r.id}
                        onClick={() => void handleReviewReport(r.id)}
                      >
                        Review
                      </button>
                    )}
                    <button
                      type="button"
                      className="primary-btn btn-sm"
                      disabled={busyId === r.id}
                      onClick={() => {
                        setResolvingReportId(resolvingReportId === r.id ? null : r.id);
                        setReportDecision('resolved');
                        setReportAction('none');
                        setReportNote('');
                      }}
                    >
                      {resolvingReportId === r.id ? 'Close' : 'Resolve'}
                    </button>
                  </div>
                )}

                {resolvingReportId === r.id && !isClosed && (
                  <div className="reject-box">
                    <div className="compact-form" style={{ width: '100%' }}>
                      <select
                        aria-label="Decision"
                        value={reportDecision}
                        onChange={(e) => {
                          const next = e.target.value as 'resolved' | 'dismissed';
                          setReportDecision(next);
                          if (next === 'dismissed') setReportAction('none');
                        }}
                      >
                        <option value="resolved">Resolve</option>
                        <option value="dismissed">Dismiss</option>
                      </select>
                      {reportDecision === 'resolved' && r.target_type === 'comment' && (
                        <select
                          aria-label="Action"
                          value={reportAction}
                          onChange={(e) => setReportAction(e.target.value as ReportModerationAction)}
                        >
                          <option value="none">No Comment Removal</option>
                          <option value="delete_comment">Soft-Delete Comment</option>
                        </select>
                      )}
                    </div>
                    <textarea
                      rows={2}
                      placeholder="Mandatory resolution note (min 5 characters)..."
                      value={reportNote}
                      onChange={(e) => setReportNote(e.target.value)}
                    />
                    <button
                      type="button"
                      className="primary-btn btn-sm"
                      disabled={busyId === r.id}
                      onClick={() => void handleResolveReport(r.id)}
                    >
                      Confirm Decision
                    </button>
                  </div>
                )}
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}
