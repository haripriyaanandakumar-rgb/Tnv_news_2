import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { Link } from 'react-router-dom';
import {
  Archive,
  CheckCircle2,
  Edit3,
  Eye,
  Flag,
  FolderPlus,
  LayoutDashboard,
  Megaphone,
  Newspaper,
  Sparkles,
  StarOff,
  Users,
  XCircle,
} from 'lucide-react';

import { EmptyState, ErrorBanner } from '@/components';
import { useAuth } from '@/context/useAuth';
import { useTaxonomy } from '@/context/useTaxonomy';
import { ApiError, adminApi, articlesApi, breakingNewsApi, newsApi, reportsApi } from '@/lib/api';
import { formatDateTime, formatDisplayDate, formatRoleLabel, formatStatusLabel } from '@/lib/format';
import type {
  AdminDashboardStats,
  AdminUser,
  ArticleDetail,
  ArticleSummary,
  BreakingNewsItem,
  Category,
  ReportItem,
  ReportModerationAction,
  ReportStatus,
  ReportTargetType,
  UserRole,
} from '@/types/api';

type AdminTab = 'publish' | 'curation' | 'categories' | 'users' | 'breaking' | 'reports';

export function AdminPage() {
  const { user, authLoading, isAdminPlus, isSuperAdmin } = useAuth();
  const { districts, reloadTaxonomy } = useTaxonomy();

  const [tab, setTab] = useState<AdminTab>('publish');
  const [stats, setStats] = useState<AdminDashboardStats | null>(null);
  const [approvedQueue, setApprovedQueue] = useState<ArticleSummary[]>([]);
  const [publishedStories, setPublishedStories] = useState<ArticleSummary[]>([]);
  const [categories, setCategories] = useState<Category[]>([]);
  const [users, setUsers] = useState<AdminUser[]>([]);
  const [breakingItems, setBreakingItems] = useState<BreakingNewsItem[]>([]);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Category creation state
  const [newCatName, setNewCatName] = useState('');
  const [newCatDesc, setNewCatDesc] = useState('');

  // User filter & editor district assignment state
  const [userSearch, setUserSearch] = useState('');
  const [editingDistrictUser, setEditingDistrictUser] = useState<AdminUser | null>(null);
  const [selectedDistrictIds, setSelectedDistrictIds] = useState<number[]>([]);

  // Breaking news state
  const [brkHeadline, setBrkHeadline] = useState('');
  const [brkDistrictId, setBrkDistrictId] = useState('');
  const [brkExpiresAt, setBrkExpiresAt] = useState('');
  const [brkFilter, setBrkFilter] = useState<'all' | 'active' | 'inactive'>('all');

  // Moderation reports state
  const [reports, setReports] = useState<ReportItem[]>([]);
  const [reportStatusFilter, setReportStatusFilter] = useState<ReportStatus | ''>('');
  const [reportTypeFilter, setReportTypeFilter] = useState<ReportTargetType | ''>('');
  const [resolvingReportId, setResolvingReportId] = useState<string | null>(null);
  const [reportDecision, setReportDecision] = useState<'resolved' | 'dismissed'>('resolved');
  const [reportAction, setReportAction] = useState<ReportModerationAction>('none');
  const [reportNote, setReportNote] = useState('');

  // Rejection & article preview state
  const [rejectId, setRejectId] = useState<string | null>(null);
  const [rejectReason, setRejectReason] = useState('');
  const [previewArticle, setPreviewArticle] = useState<ArticleDetail | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  // Category edit state
  const [editingCategoryId, setEditingCategoryId] = useState<number | null>(null);
  const [editCatName, setEditCatName] = useState('');
  const [editCatDesc, setEditCatDesc] = useState('');

  const loadAll = useCallback(async () => {
    if (!user || !isAdminPlus) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const [statsRes, approvedRes, pubRes, featuredRes, catsRes, usersRes, brkRes, reportsRes] = await Promise.all([
        adminApi.getStats(),
        adminApi.listApproved({ limit: 30 }),
        newsApi.list({ limit: 20 }),
        adminApi.listFeatured(1, 20),
        adminApi.listCategories(true),
        adminApi.listUsers({ search: userSearch.trim() || undefined, limit: 50 }),
        breakingNewsApi.list({ include_inactive: true, include_expired: true }),
        reportsApi.list({ limit: 50 }),
      ]);
      const mergedPublished = new Map<string, ArticleSummary>();
      featuredRes.items.forEach((item) => mergedPublished.set(item.id, item));
      pubRes.items.forEach((item) => mergedPublished.set(item.id, item));
      setStats(statsRes);
      setApprovedQueue(approvedRes.items);
      setPublishedStories(Array.from(mergedPublished.values()));
      setCategories(catsRes.items);
      setUsers(usersRes.items);
      setBreakingItems(brkRes.items);
      setReports(reportsRes.items);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to load admin workspace.');
    } finally {
      setLoading(false);
    }
  }, [user, isAdminPlus, userSearch]);

  useEffect(() => {
    if (!authLoading) void loadAll();
  }, [authLoading, loadAll]);

  if (!authLoading && (!user || !isAdminPlus)) {
    return (
      <div className="simple-page">
        <EmptyState
          title="Administrator access required"
          text="Only Admin and Super Admin accounts can publish articles, curate featured news, or manage users."
          actionLabel={user ? 'Back to Home' : 'Sign in'}
          actionTo={user ? '/' : '/login'}
        />
      </div>
    );
  }

  const handlePreview = async (articleId: string) => {
    if (previewArticle?.id === articleId) {
      setPreviewArticle(null);
      return;
    }
    setError(null);
    try {
      const detail = await articlesApi.getById(articleId);
      setPreviewArticle(detail);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to load article preview.');
    }
  };

  const handlePublish = async (articleId: string) => {
    setError(null);
    setNotice(null);
    setBusyId(articleId);
    try {
      await adminApi.publish(articleId);
      setNotice('Article published live and notifications queued.');
      if (previewArticle?.id === articleId) setPreviewArticle(null);
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to publish article.');
    } finally {
      setBusyId(null);
    }
  };

  const handleAdminReject = async (articleId: string) => {
    if (rejectReason.trim().length < 10) {
      setError('Rejection reason must be at least 10 characters.');
      return;
    }
    setError(null);
    setBusyId(articleId);
    try {
      await adminApi.reject(articleId, rejectReason.trim());
      setRejectId(null);
      setRejectReason('');
      if (previewArticle?.id === articleId) setPreviewArticle(null);
      setNotice('Article declined and author notified.');
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to reject article.');
    } finally {
      setBusyId(null);
    }
  };

  const handleArchive = async (articleId: string) => {
    setError(null);
    setBusyId(articleId);
    try {
      await adminApi.archive(articleId, 'Archived by newsroom administrator.');
      setNotice('Article archived.');
      if (previewArticle?.id === articleId) setPreviewArticle(null);
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to archive article.');
    } finally {
      setBusyId(null);
    }
  };

  const handleToggleFeature = async (article: ArticleSummary) => {
    setError(null);
    try {
      if (article.is_featured) {
        await adminApi.unfeature(article.id);
        setNotice(`Removed "${article.title}" from featured stories.`);
      } else {
        await adminApi.feature(article.id, 1);
        setNotice(`Featured "${article.title}" on the homepage carousel.`);
      }
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to update featured status.');
    }
  };

  const handleCreateCategory = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    try {
      await adminApi.createCategory({
        name: newCatName.trim(),
        description: newCatDesc.trim() || undefined,
      });
      setNewCatName('');
      setNewCatDesc('');
      setNotice('Category created.');
      await Promise.all([loadAll(), reloadTaxonomy()]);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to create category.');
    }
  };

  const handleUpdateCategory = async (categoryId: number) => {
    if (editCatName.trim().length < 2) {
      setError('Category name must be at least 2 characters.');
      return;
    }
    setError(null);
    try {
      await adminApi.updateCategory(categoryId, {
        name: editCatName.trim(),
        description: editCatDesc.trim() || null,
      });
      setEditingCategoryId(null);
      setNotice('Category updated.');
      await Promise.all([loadAll(), reloadTaxonomy()]);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to update category.');
    }
  };

  const handleToggleCategory = async (cat: Category) => {
    setError(null);
    try {
      await adminApi.updateCategoryStatus(cat.id, !cat.is_active);
      setNotice(`Category "${cat.name}" ${cat.is_active ? 'deactivated' : 'activated'}.`);
      await Promise.all([loadAll(), reloadTaxonomy()]);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to update category.');
    }
  };

  const handleRoleChange = async (target: AdminUser, newRole: UserRole) => {
    setError(null);
    try {
      await adminApi.updateUserRole(target.id, newRole, 'Updated via Admin Console');
      setNotice(`Updated ${target.full_name}'s role to ${formatRoleLabel(newRole)}.`);
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Role update failed.');
    }
  };

  const handleStatusToggle = async (target: AdminUser) => {
    setError(null);
    try {
      await adminApi.updateUserStatus(target.id, !target.is_active, 'Status toggled by admin');
      setNotice(
        `${target.full_name} has been ${target.is_active ? 'deactivated' : 'reactivated'}.`
      );
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Status update failed.');
    }
  };

  const handleSaveEditorDistricts = async () => {
    if (!editingDistrictUser) return;
    setError(null);
    try {
      await adminApi.assignEditorDistricts(editingDistrictUser.id, selectedDistrictIds);
      setNotice(`Updated assigned districts for ${editingDistrictUser.full_name}.`);
      setEditingDistrictUser(null);
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to assign districts.');
    }
  };

  const handleCreateBreaking = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setNotice(null);
    try {
      await breakingNewsApi.create({
        headline: brkHeadline.trim(),
        district_id: brkDistrictId ? Number(brkDistrictId) : null,
        is_active: true,
        expires_at: brkExpiresAt ? new Date(brkExpiresAt).toISOString() : null,
      });
      setBrkHeadline('');
      setBrkDistrictId('');
      setBrkExpiresAt('');
      setNotice('Breaking news alert published.');
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to create breaking news.');
    }
  };

  const handleToggleBreaking = async (item: BreakingNewsItem) => {
    setError(null);
    setNotice(null);
    setBusyId(item.id);
    const isExpired = Boolean(item.expires_at && new Date(item.expires_at) <= new Date());
    try {
      const nextActive = !item.is_active;
      await breakingNewsApi.update(
        item.id,
        nextActive && isExpired
          ? { is_active: true, expires_at: null }
          : { is_active: nextActive }
      );
      setNotice(
        nextActive
          ? 'Breaking news alert reactivated on the live ticker.'
          : 'Breaking news alert deactivated.'
      );
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to update breaking alert.');
    } finally {
      setBusyId(null);
    }
  };

  const handleReviewReport = async (reportId: string) => {
    setError(null);
    setNotice(null);
    setBusyId(reportId);
    try {
      await reportsApi.review(reportId);
      setNotice('Report moved to Under Review.');
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to mark report under review.');
    } finally {
      setBusyId(null);
    }
  };

  const handleResolveReport = async (reportId: string) => {
    if (reportNote.trim().length < 5) {
      setError('Resolution note must be at least 5 characters.');
      return;
    }
    setError(null);
    setNotice(null);
    setBusyId(reportId);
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
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to resolve moderation report.');
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="simple-page">
      <div className="page-heading">
        <div>
          <span className="page-kicker">
            <LayoutDashboard size={16} /> Admin workspace
          </span>
          <h1>Newsroom Control Center</h1>
        </div>
        <Link to="/epaper" className="outline-btn btn-sm">
          <Newspaper size={14} /> Manage E-Paper Editions
        </Link>
      </div>

      {stats && (
        <div className="admin-stats">
          <div>
            <span>Published stories</span>
            <strong>{stats.total_published_articles}</strong>
            <small>{stats.total_featured_articles} featured live</small>
          </div>
          <div>
            <span>Awaiting approval / publish</span>
            <strong>
              {stats.total_pending_review_articles + stats.total_editor_approved_articles}
            </strong>
            <small>
              {stats.total_editor_approved_articles} editor-approved ·{' '}
              {stats.total_pending_review_articles} pending review
            </small>
          </div>
          <div>
            <span>Platform accounts</span>
            <strong>{stats.total_users}</strong>
            <small>
              {stats.total_volunteers} volunteers · {stats.total_editors} editors ·{' '}
              {stats.total_active_categories} categories
            </small>
          </div>
        </div>
      )}

      <div className="tab-strip" role="tablist" aria-label="Admin sections">
        {(
          [
            ['publish', `Publish Queue (${approvedQueue.length})`],
            [
              'reports',
              `Moderation Reports (${
                reports.filter((r) => r.status === 'open' || r.status === 'under_review').length
              })`,
            ],
            ['curation', 'Featured Stories'],
            ['categories', 'Categories'],
            ['users', 'Users & RBAC'],
            ['breaking', `Breaking Alerts (${breakingItems.length})`],
          ] as [AdminTab, string][]
        ).map(([key, label]) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={tab === key}
            className={`category-pill ${tab === key ? 'is-active' : ''}`}
            onClick={() => setTab(key)}
          >
            {label}
          </button>
        ))}
      </div>

      {error && <ErrorBanner message={error} onRetry={() => void loadAll()} />}
      {notice && (
        <div className="success-banner" role="status" aria-live="polite">
          {notice}
        </div>
      )}

      {loading ? (
        <p className="muted-note">Loading newsroom data...</p>
      ) : (
        <>
          {tab === 'publish' && (
            <div className="admin-card">
              <div className="panel-heading">
                <h2>Editor-Approved Publication Queue</h2>
                {stats && stats.total_pending_review_articles > 0 && (
                  <Link to="/editor" className="outline-btn btn-sm">
                    Review {stats.total_pending_review_articles} Pending in Editorial Desk
                  </Link>
                )}
              </div>
              {approvedQueue.length === 0 ? (
                <p className="muted-note">No editor-approved articles waiting to be published.</p>
              ) : (
                approvedQueue.map((item) => (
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
                            ? 'Authors cannot publish their own articles'
                            : 'Publish live to public news feed'
                        }
                        onClick={() => void handlePublish(item.id)}
                      >
                        <CheckCircle2 size={13} /> Publish Live
                      </button>
                      <button
                        type="button"
                        className="outline-btn btn-sm danger-outline"
                        disabled={busyId === item.id || item.author.id === user?.id}
                        onClick={() => {
                          setRejectId(rejectId === item.id ? null : item.id);
                          setRejectReason('');
                        }}
                      >
                        <XCircle size={13} /> Decline
                      </button>
                      <button
                        type="button"
                        className="outline-btn btn-sm"
                        disabled={busyId === item.id}
                        onClick={() => void handleArchive(item.id)}
                      >
                        <Archive size={13} /> Archive
                      </button>
                    </div>
                    {rejectId === item.id && (
                      <div className="reject-box">
                        <textarea
                          rows={2}
                          placeholder="Reason for declining publication (min 10 chars)..."
                          value={rejectReason}
                          onChange={(e) => setRejectReason(e.target.value)}
                        />
                        <button
                          type="button"
                          className="primary-btn btn-sm"
                          disabled={busyId === item.id}
                          onClick={() => void handleAdminReject(item.id)}
                        >
                          Confirm Decline
                        </button>
                      </div>
                    )}
                    {previewArticle?.id === item.id && (
                      <div className="preview-drawer">
                        <p className="preview-body">{previewArticle.content}</p>
                      </div>
                    )}
                  </div>
                ))
              )}
            </div>
          )}

          {tab === 'curation' && (
            <div className="admin-card">
              <h2>Published Articles &amp; Homepage Featured Carousel</h2>
              {publishedStories.map((art) => (
                <div className="queue-item" key={art.id}>
                  <span>{art.is_featured ? '★' : '•'}</span>
                  <div>
                    <strong>{art.title}</strong>
                    <small>
                      {art.category.name} · {art.district.name} ·{' '}
                      {formatDisplayDate(art.published_at)}
                    </small>
                  </div>
                  <div className="comment-btn-row">
                    <button
                      type="button"
                      className={art.is_featured ? 'primary-btn btn-sm' : 'outline-btn btn-sm'}
                      onClick={() => void handleToggleFeature(art)}
                    >
                      {art.is_featured ? <StarOff size={13} /> : <Sparkles size={13} />}
                      {art.is_featured ? 'Unfeature' : 'Feature'}
                    </button>
                    <button
                      type="button"
                      className="outline-btn btn-sm"
                      onClick={() => void handleArchive(art.id)}
                    >
                      <Archive size={13} /> Archive
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}

          {tab === 'categories' && (
            <div className="admin-card">
              <h2>
                <FolderPlus size={17} /> Manage Categories
              </h2>
              <form className="compact-form" onSubmit={(e) => void handleCreateCategory(e)}>
                <input
                  type="text"
                  required
                  minLength={2}
                  maxLength={80}
                  value={newCatName}
                  onChange={(e) => setNewCatName(e.target.value)}
                  placeholder="New category name (e.g. Environment)"
                />
                <input
                  type="text"
                  maxLength={500}
                  value={newCatDesc}
                  onChange={(e) => setNewCatDesc(e.target.value)}
                  placeholder="Optional description"
                />
                <button type="submit" className="primary-btn btn-sm">
                  Create Category
                </button>
              </form>

              {categories.map((cat) => (
                <div className="workflow-row" key={cat.id}>
                  <div className="workflow-row-main">
                    {editingCategoryId === cat.id ? (
                      <div className="compact-form">
                        <input
                          type="text"
                          value={editCatName}
                          onChange={(e) => setEditCatName(e.target.value)}
                          placeholder="Category name"
                          aria-label="Edit category name"
                        />
                        <input
                          type="text"
                          value={editCatDesc}
                          onChange={(e) => setEditCatDesc(e.target.value)}
                          placeholder="Category description"
                          aria-label="Edit category description"
                        />
                      </div>
                    ) : (
                      <>
                        <strong>
                          #{cat.id} {cat.name}{' '}
                          {!cat.is_active && <em className="muted-note">(Inactive)</em>}
                        </strong>
                        <small className="muted-note">
                          {cat.published_articles_count} published · slug: {cat.slug}
                          {cat.description ? ` · ${cat.description}` : ''}
                        </small>
                      </>
                    )}
                  </div>
                  <div className="workflow-row-actions">
                    {editingCategoryId === cat.id ? (
                      <>
                        <button
                          type="button"
                          className="primary-btn btn-sm"
                          onClick={() => void handleUpdateCategory(cat.id)}
                        >
                          Save
                        </button>
                        <button
                          type="button"
                          className="outline-btn btn-sm"
                          onClick={() => setEditingCategoryId(null)}
                        >
                          Cancel
                        </button>
                      </>
                    ) : (
                      <button
                        type="button"
                        className="outline-btn btn-sm"
                        onClick={() => {
                          setEditingCategoryId(cat.id);
                          setEditCatName(cat.name);
                          setEditCatDesc(cat.description || '');
                        }}
                      >
                        <Edit3 size={13} /> Edit
                      </button>
                    )}
                    <button
                      type="button"
                      className="outline-btn btn-sm"
                      onClick={() => void handleToggleCategory(cat)}
                    >
                      {cat.is_active ? 'Deactivate' : 'Activate'}
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}

          {tab === 'users' && (
            <div className="admin-card">
              <div className="panel-heading">
                <h2>
                  <Users size={17} /> User Accounts &amp; RBAC
                </h2>
                <input
                  type="search"
                  className="inline-select"
                  value={userSearch}
                  onChange={(e) => setUserSearch(e.target.value)}
                  placeholder="Filter by name or email..."
                />
              </div>

              {users.map((u) => {
                const isSelf = u.id === user?.id;
                const targetIsAdmin = u.role === 'admin' || u.role === 'super_admin';
                const canChangeRole = !isSelf && (!targetIsAdmin || isSuperAdmin);
                return (
                  <div className="workflow-row" key={u.id}>
                    <div className="workflow-row-main">
                      <strong>
                        {u.full_name} {!u.is_active && '(Inactive)'}
                      </strong>
                      <small className="muted-note">
                        {u.email} · Joined {formatDisplayDate(u.created_at)}
                        {u.role === 'editor' &&
                          ` · Districts: ${u.assigned_district_ids.length || 'None'}`}
                      </small>
                    </div>
                    <div className="workflow-row-actions">
                      <select
                        aria-label={`Role for ${u.full_name}`}
                        className="inline-select"
                        disabled={!canChangeRole}
                        value={u.role}
                        onChange={(e) => void handleRoleChange(u, e.target.value as UserRole)}
                      >
                        <option value="reader">Reader</option>
                        <option value="volunteer">Volunteer</option>
                        <option value="editor">Editor</option>
                        {(isSuperAdmin || u.role === 'admin') && (
                          <option value="admin">Admin</option>
                        )}
                        {(isSuperAdmin || u.role === 'super_admin') && (
                          <option value="super_admin">Super Admin</option>
                        )}
                      </select>

                      {u.role === 'editor' && !isSelf && (
                        <button
                          type="button"
                          className="outline-btn btn-sm"
                          onClick={() => {
                            setEditingDistrictUser(u);
                            setSelectedDistrictIds(u.assigned_district_ids);
                          }}
                        >
                          Districts
                        </button>
                      )}

                      {!isSelf && (!targetIsAdmin || isSuperAdmin) && (
                        <button
                          type="button"
                          className="outline-btn btn-sm"
                          onClick={() => void handleStatusToggle(u)}
                        >
                          {u.is_active ? 'Deactivate' : 'Activate'}
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}

              {editingDistrictUser && (
                <div className="district-assign-box">
                  <h3>Assign Districts to {editingDistrictUser.full_name}</h3>
                  <div className="district-checkbox-grid">
                    {districts.map((d) => (
                      <label key={d.id} className="consent-check">
                        <input
                          type="checkbox"
                          checked={selectedDistrictIds.includes(d.id)}
                          onChange={(e) =>
                            setSelectedDistrictIds((prev) =>
                              e.target.checked
                                ? [...prev, d.id]
                                : prev.filter((id) => id !== d.id)
                            )
                          }
                        />
                        <span>{d.name}</span>
                      </label>
                    ))}
                  </div>
                  <div className="comment-btn-row">
                    <button
                      type="button"
                      className="primary-btn btn-sm"
                      onClick={() => void handleSaveEditorDistricts()}
                    >
                      Save Assignments
                    </button>
                    <button
                      type="button"
                      className="outline-btn btn-sm"
                      onClick={() => setEditingDistrictUser(null)}
                    >
                      Cancel
                    </button>
                  </div>
                </div>
              )}
            </div>
          )}

          {tab === 'breaking' && (
            <div className="admin-card">
              <div className="panel-heading">
                <h2>
                  <Megaphone size={17} /> Breaking News Alerts
                </h2>
                <div className="comment-btn-row">
                  {(['all', 'active', 'inactive'] as const).map((f) => (
                    <button
                      key={f}
                      type="button"
                      className={brkFilter === f ? 'primary-btn btn-sm' : 'outline-btn btn-sm'}
                      onClick={() => setBrkFilter(f)}
                    >
                      {f === 'all' ? 'All' : f === 'active' ? 'Active' : 'Inactive'}
                    </button>
                  ))}
                </div>
              </div>
              <form className="compact-form" onSubmit={(e) => void handleCreateBreaking(e)}>
                <input
                  type="text"
                  required
                  minLength={8}
                  maxLength={240}
                  value={brkHeadline}
                  onChange={(e) => setBrkHeadline(e.target.value)}
                  placeholder="Breaking news ticker headline..."
                />
                <select
                  aria-label="Breaking news district"
                  value={brkDistrictId}
                  onChange={(e) => setBrkDistrictId(e.target.value)}
                >
                  <option value="">Statewide (All Tamil Nadu)</option>
                  {districts.map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.name}
                    </option>
                  ))}
                </select>
                <input
                  type="datetime-local"
                  aria-label="Optional expiration time"
                  value={brkExpiresAt}
                  onChange={(e) => setBrkExpiresAt(e.target.value)}
                  title="Optional expiration date/time"
                />
                <button type="submit" className="primary-btn btn-sm">
                  Publish Alert
                </button>
              </form>

              {breakingItems
                .filter((b) =>
                  brkFilter === 'all' ? true : brkFilter === 'active' ? b.is_active : !b.is_active
                )
                .map((b) => {
                  const isExpired = Boolean(b.expires_at && new Date(b.expires_at) <= new Date());
                  return (
                    <div className="queue-item" key={b.id}>
                      <span>{b.is_active && !isExpired ? '!' : '•'}</span>
                      <div>
                        <div className="badge-row">
                          <span
                            className={`status-pill ${
                              b.is_active && !isExpired ? 'status-published' : 'status-rejected'
                            }`}
                          >
                            {isExpired ? 'Expired' : b.is_active ? 'Active' : 'Inactive'}
                          </span>
                          <small className="muted-note">
                            {b.district ? b.district.name : 'Statewide'} ·{' '}
                            {formatDisplayDate(b.created_at)}
                            {b.expires_at ? ` · Expires ${formatDateTime(b.expires_at)}` : ''}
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
                        {b.is_active ? 'Deactivate' : isExpired ? 'Clear Expiry & Reactivate' : 'Reactivate'}
                      </button>
                    </div>
                  );
                })}
              {breakingItems.filter((b) =>
                brkFilter === 'all' ? true : brkFilter === 'active' ? b.is_active : !b.is_active
              ).length === 0 && (
                <p className="muted-note">No breaking news alerts match the selected filter.</p>
              )}
              <small className="muted-note">
                Reactivating an inactive alert immediately restores it to the public ticker (if not expired).
              </small>
            </div>
          )}

          {tab === 'reports' && (
            <div className="admin-card">
              <div className="panel-heading">
                <h2>
                  <Flag size={17} /> Content Moderation Reports
                </h2>
                <div className="heading-controls">
                  <select
                    aria-label="Filter reports by status"
                    className="inline-select"
                    value={reportStatusFilter}
                    onChange={(e) => setReportStatusFilter(e.target.value as ReportStatus | '')}
                  >
                    <option value="">All Statuses</option>
                    <option value="open">Open</option>
                    <option value="under_review">Under Review</option>
                    <option value="resolved">Resolved</option>
                    <option value="dismissed">Dismissed</option>
                  </select>
                  <select
                    aria-label="Filter reports by target type"
                    className="inline-select"
                    value={reportTypeFilter}
                    onChange={(e) => setReportTypeFilter(e.target.value as ReportTargetType | '')}
                  >
                    <option value="">All Targets</option>
                    <option value="article">Articles</option>
                    <option value="comment">Comments</option>
                  </select>
                </div>
              </div>

              {reports.filter(
                (r) =>
                  (!reportStatusFilter || r.status === reportStatusFilter) &&
                  (!reportTypeFilter || r.target_type === reportTypeFilter)
              ).length === 0 ? (
                <p className="muted-note">No moderation reports match the current filters.</p>
              ) : (
                reports
                  .filter(
                    (r) =>
                      (!reportStatusFilter || r.status === reportStatusFilter) &&
                      (!reportTypeFilter || r.target_type === reportTypeFilter)
                  )
                  .map((r) => {
                    const isClosed = r.status === 'resolved' || r.status === 'dismissed';
                    return (
                      <div className="workflow-row" key={r.id}>
                        <div className="workflow-row-main">
                          <div className="badge-row">
                            <span
                              className={`status-pill ${
                                r.status === 'resolved'
                                  ? 'status-published'
                                  : r.status === 'open'
                                    ? 'status-rejected'
                                    : ''
                              }`}
                            >
                              {formatStatusLabel(r.status)}
                            </span>
                            <span className="category-pill">{r.target_type}</span>
                            {r.target.district_name && (
                              <span className="district-pill">{r.target.district_name}</span>
                            )}
                            <small className="muted-note">
                              Reported by {r.reporter.full_name} · {formatDateTime(r.created_at)}
                            </small>
                          </div>

                          <strong className="workflow-title">Reason: {r.reason}</strong>
                          {r.details && <p className="muted-note">Details: {r.details}</p>}

                          <div className="preview-drawer">
                            {r.target.article_title && (
                              <div>
                                <strong>Article: </strong>
                                {r.target.article_slug && r.target.article_status === 'published' ? (
                                  <Link to={`/article/${r.target.article_slug}`}>
                                    {r.target.article_title}
                                  </Link>
                                ) : (
                                  <span>{r.target.article_title}</span>
                                )}
                                {r.target.article_status && (
                                  <small className="muted-note">
                                    {' '}
                                    ({formatStatusLabel(r.target.article_status)})
                                  </small>
                                )}
                              </div>
                            )}
                            {r.target_type === 'comment' && (
                              <div>
                                <strong>Comment by {r.target.target_author_name || 'User'}: </strong>
                                <span>{r.target.comment_content}</span>
                              </div>
                            )}
                          </div>

                          {r.resolution_note && (
                            <small className="muted-note">
                              Resolution: {r.resolution_note}
                              {r.resolver ? ` — ${r.resolver.full_name}` : ''}
                              {r.resolved_at ? ` (${formatDateTime(r.resolved_at)})` : ''}
                            </small>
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
                                Mark Under Review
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
                              {resolvingReportId === r.id ? 'Close Panel' : 'Resolve / Dismiss'}
                            </button>
                          </div>
                        )}

                        {resolvingReportId === r.id && !isClosed && (
                          <div className="reject-box">
                            <div className="compact-form" style={{ width: '100%' }}>
                              <select
                                aria-label="Moderation decision"
                                value={reportDecision}
                                onChange={(e) => {
                                  const next = e.target.value as 'resolved' | 'dismissed';
                                  setReportDecision(next);
                                  if (next === 'dismissed') setReportAction('none');
                                }}
                              >
                                <option value="resolved">Resolve (Valid Report)</option>
                                <option value="dismissed">Dismiss (No Violation)</option>
                              </select>
                              {reportDecision === 'resolved' && (
                                <select
                                  aria-label="Moderation action"
                                  value={reportAction}
                                  onChange={(e) =>
                                    setReportAction(e.target.value as ReportModerationAction)
                                  }
                                >
                                  <option value="none">No Content Removal</option>
                                  {r.target_type === 'comment' && (
                                    <option value="delete_comment">Soft-Delete Reported Comment</option>
                                  )}
                                  {r.target_type === 'article' && (
                                    <option value="archive_article">Archive Reported Article</option>
                                  )}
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
          )}
        </>
      )}
    </div>
  );
}
