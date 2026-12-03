import { useEffect, useState, type FormEvent } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import {
  AlertCircle,
  Bookmark,
  BookmarkCheck,
  CalendarDays,
  ChevronLeft,
  ChevronRight,
  Edit3,
  Eye,
  EyeOff,
  Flag,
  Heart,
  MapPin,
  MessageCircle,
  Newspaper,
  RefreshCw,
  Reply,
  Send,
  Sparkles,
  Trash2,
} from 'lucide-react';

import { useAuth } from '@/context/useAuth';
import { useTaxonomy } from '@/context/useTaxonomy';
import { ApiError, engagementApi, reportsApi } from '@/lib/api';
import { formatCompactCount, formatDateTime, formatDisplayDate } from '@/lib/format';
import { Logo } from '@/layout';
import type { ArticleSummary, CommentItem } from '@/types/api';

export function ArticleCover({
  src,
  alt,
  className = '',
}: {
  src: string | null | undefined;
  alt: string;
  className?: string;
}) {
  if (src) {
    return <img src={src} alt={alt} loading="lazy" className={className} />;
  }
  return (
    <div className={`cover-fallback ${className}`} aria-hidden="true">
      <Newspaper size={28} />
      <span>TNV NEWS</span>
    </div>
  );
}

export function StatLine({
  article,
  compact = false,
  onLike,
}: {
  article: ArticleSummary;
  compact?: boolean;
  onLike?: (id: string) => void;
}) {
  return (
    <div className={`stat-line ${compact ? 'compact' : ''}`}>
      <span>
        <CalendarDays size={14} />
        {formatDisplayDate(article.published_at || article.created_at)}
      </span>
      {onLike ? (
        <button
          type="button"
          className={`like-btn ${article.is_liked_by_current_user ? 'is-liked' : ''}`}
          onClick={() => onLike(article.id)}
          aria-label={article.is_liked_by_current_user ? 'Unlike article' : 'Like article'}
          aria-pressed={article.is_liked_by_current_user}
        >
          <Heart
            size={14}
            fill={article.is_liked_by_current_user ? 'currentColor' : 'none'}
          />
          {article.likes_count}
        </button>
      ) : (
        <span>
          <Heart size={14} />
          {article.likes_count}
        </span>
      )}
      <span>
        <MessageCircle size={14} />
        {article.comments_count}
      </span>
    </div>
  );
}

export function ArticleCard({
  article,
  onSave,
  onLike,
}: {
  article: ArticleSummary;
  onSave: (id: string) => void;
  onLike: (id: string) => void;
}) {
  const saved = article.is_bookmarked_by_current_user;
  return (
    <article className="article-card">
      <Link to={`/article/${article.slug}`} className="card-image-wrap">
        <ArticleCover src={article.cover_image_url} alt={article.title} />
        <div className="image-tags">
          <span className="tag">{article.category.name}</span>
          <span className="tag tag-dark">
            <MapPin size={11} />
            {article.district.name}
          </span>
        </div>
      </Link>
      <div className="card-copy">
        <Link to={`/article/${article.slug}`} className="card-title-link">
          <h3>{article.title}</h3>
        </Link>
        <p>{article.description}</p>
        <div className="card-footer">
          <StatLine article={article} compact onLike={onLike} />
          <button
            type="button"
            className={`save-btn ${saved ? 'is-saved' : ''}`}
            onClick={() => onSave(article.id)}
            aria-label={saved ? 'Remove from saved' : 'Save article'}
            aria-pressed={saved}
          >
            {saved ? <BookmarkCheck size={16} /> : <Bookmark size={16} />}
          </button>
        </div>
      </div>
    </article>
  );
}

export function Featured({
  items,
  onSave,
}: {
  items: ArticleSummary[];
  onSave: (id: string) => void;
}) {
  const [index, setIndex] = useState(0);

  useEffect(() => {
    setIndex(0);
  }, [items.length]);

  useEffect(() => {
    if (items.length <= 1) return;
    const timer = window.setInterval(
      () => setIndex((current) => (current + 1) % items.length),
      7000
    );
    return () => window.clearInterval(timer);
  }, [items.length]);

  if (items.length === 0) return null;
  const feature = items[index % items.length];
  const saved = feature.is_bookmarked_by_current_user;

  return (
    <section className="featured">
      <ArticleCover src={feature.cover_image_url} alt={feature.title} />
      <div className="featured-shade" />
      <div className="featured-content">
        <div className="featured-top">
          <span className="featured-badge">
            <Sparkles size={13} /> Featured
          </span>
          {items.length > 1 && (
            <div className="carousel-arrows">
              <button
                type="button"
                onClick={() => setIndex((index - 1 + items.length) % items.length)}
                aria-label="Previous story"
              >
                <ChevronLeft size={18} />
              </button>
              <button
                type="button"
                onClick={() => setIndex((index + 1) % items.length)}
                aria-label="Next story"
              >
                <ChevronRight size={18} />
              </button>
            </div>
          )}
        </div>
        <div className="featured-text">
          <div className="badge-row">
            <span className="category-pill">{feature.category.name}</span>
            <span className="district-pill">
              <MapPin size={12} /> {feature.district.name}
            </span>
          </div>
          <Link to={`/article/${feature.slug}`}>
            <h1>{feature.title}</h1>
          </Link>
          <p>{feature.description}</p>
          <div className="featured-stats">
            <StatLine article={feature} />
            <button
              type="button"
              className={`feature-save ${saved ? 'is-saved' : ''}`}
              onClick={() => onSave(feature.id)}
              aria-label="Save featured article"
              aria-pressed={saved}
            >
              {saved ? <BookmarkCheck size={17} /> : <Bookmark size={17} />}
            </button>
          </div>
        </div>
        {items.length > 1 && (
          <div className="dots">
            {items.map((item, itemIndex) => (
              <button
                type="button"
                className={itemIndex === index ? 'active' : ''}
                key={item.id}
                onClick={() => setIndex(itemIndex)}
                aria-label={`Go to story ${itemIndex + 1}`}
              />
            ))}
          </div>
        )}
      </div>
    </section>
  );
}

export function SectionTitle({ title }: { title: string }) {
  return (
    <div className="section-title">
      <h2>
        <span />
        {title}
      </h2>
    </div>
  );
}

export function EmptyState({
  title,
  text,
  actionLabel = 'Back to Home',
  actionTo = '/',
}: {
  title: string;
  text: string;
  actionLabel?: string;
  actionTo?: string;
}) {
  return (
    <div className="empty-state">
      <div className="empty-icon">
        <Newspaper size={22} />
      </div>
      <h2>{title}</h2>
      <p>{text}</p>
      <Link to={actionTo} className="primary-btn">
        {actionLabel}
      </Link>
    </div>
  );
}

export function ErrorBanner({
  message,
  onRetry,
}: {
  message: string;
  onRetry?: () => void;
}) {
  return (
    <div className="error-banner" role="alert" aria-live="polite">
      <div className="error-banner-copy">
        <AlertCircle size={18} />
        <span>{message}</span>
      </div>
      {onRetry && (
        <button type="button" className="outline-btn" onClick={onRetry}>
          <RefreshCw size={14} /> Retry
        </button>
      )}
    </div>
  );
}

export function LoadingGrid({ count = 6 }: { count?: number }) {
  return (
    <div className="article-grid" aria-busy="true" aria-label="Loading articles">
      {Array.from({ length: count }).map((_, idx) => (
        <div className="article-card skeleton-card" key={idx}>
          <div className="skeleton-img" />
          <div className="card-copy">
            <div className="skeleton-line short" />
            <div className="skeleton-line" />
            <div className="skeleton-line" />
          </div>
        </div>
      ))}
    </div>
  );
}

export function LoginCard({ signup = false }: { signup?: boolean }) {
  const navigate = useNavigate();
  const location = useLocation();
  const { login, register } = useAuth();
  const { districts } = useTaxonomy();

  const [fullName, setFullName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [preferredDistrictId, setPreferredDistrictId] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const redirectTarget =
    (location.state as { from?: string } | null)?.from && typeof (location.state as { from?: string }).from === 'string'
      ? (location.state as { from: string }).from
      : '/';

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setErrorMsg(null);
    if (signup) {
      if (fullName.trim().length < 2) {
        setErrorMsg('Full name must be at least 2 characters.');
        return;
      }
      if (password.length < 8 || !/[A-Za-z]/.test(password) || !/\d/.test(password)) {
        setErrorMsg('Password must be at least 8 characters and include both letters and numbers.');
        return;
      }
    }

    setSubmitting(true);
    try {
      if (signup) {
        await register({
          full_name: fullName.trim(),
          email: email.trim(),
          password,
          preferred_district_id: preferredDistrictId ? Number(preferredDistrictId) : null,
        });
      } else {
        await login(email.trim(), password);
      }
      navigate(redirectTarget, { replace: true });
    } catch (err) {
      setErrorMsg(
        err instanceof ApiError ? err.message : 'Authentication failed. Please try again.'
      );
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="auth-page">
      <div className="auth-card">
        <Logo />
        <div className="auth-title">
          <h1>{signup ? 'Create your reader account' : 'Welcome back'}</h1>
          <p>
            {signup
              ? 'Join the TNV News community and follow the stories that matter.'
              : 'Sign in to save stories, subscribe to districts, and share your voice.'}
          </p>
        </div>

        <form onSubmit={(e) => void handleSubmit(e)} aria-label={signup ? 'Sign up form' : 'Sign in form'}>
          {signup && (
            <label htmlFor="auth-fullname">
              <span className="field-label">
                Full name <span className="req-star" aria-hidden="true">*</span>
              </span>
              <input
                id="auth-fullname"
                name="full_name"
                required
                minLength={2}
                maxLength={120}
                autoComplete="name"
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                placeholder="Kavitha Raj"
              />
            </label>
          )}

          <label htmlFor="auth-email">
            <span className="field-label">
              Email address <span className="req-star" aria-hidden="true">*</span>
            </span>
            <input
              id="auth-email"
              name="email"
              type="email"
              required
              autoComplete={signup ? 'email' : 'username'}
              autoCorrect="off"
              autoCapitalize="none"
              spellCheck={false}
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="you@example.com"
            />
          </label>

          <label htmlFor="auth-password">
            <span className="field-label">
              Password <span className="req-star" aria-hidden="true">*</span>
            </span>
            <div className="password-wrap">
              <input
                id="auth-password"
                name="password"
                type={showPassword ? 'text' : 'password'}
                required
                minLength={signup ? 8 : 1}
                autoComplete={signup ? 'new-password' : 'current-password'}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder={signup ? '8+ chars with letters & digits' : 'Enter your password'}
              />
              <button
                type="button"
                className="pw-toggle"
                aria-pressed={showPassword}
                aria-label={showPassword ? 'Hide password' : 'Show password'}
                onClick={() => setShowPassword((prev) => !prev)}
              >
                {showPassword ? <EyeOff size={16} /> : <Eye size={16} />}
              </button>
            </div>
          </label>

          {signup && (
            <label htmlFor="auth-district">
              Preferred district (optional)
              <select
                id="auth-district"
                name="preferred_district_id"
                value={preferredDistrictId}
                onChange={(e) => setPreferredDistrictId(e.target.value)}
              >
                <option value="">Select preferred district</option>
                {districts.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name}
                  </option>
                ))}
              </select>
            </label>
          )}

          {errorMsg && (
            <div className="inline-error" role="alert" aria-live="polite">
              {errorMsg}
            </div>
          )}

          <button className="primary-btn" type="submit" disabled={submitting}>
            {submitting
              ? signup
                ? 'Creating account...'
                : 'Signing in...'
              : signup
                ? 'Create account'
                : 'Sign in'}
          </button>
        </form>

        <p className="auth-note">
          {signup ? 'Already have an account? ' : 'New to TNV News? '}
          <Link to={signup ? '/login' : '/signup'}>
            {signup ? 'Sign in' : 'Create an account'}
          </Link>
        </p>
      </div>
    </div>
  );
}

export function CommentSection({
  articleId,
  articleDistrictId,
  onCountChange,
}: {
  articleId: string;
  articleDistrictId: number;
  onCountChange?: (delta: number) => void;
}) {
  const { user, isAdminPlus, isEditorPlus } = useAuth();
  const [comments, setComments] = useState<CommentItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [newContent, setNewContent] = useState('');
  const [replyTo, setReplyTo] = useState<string | null>(null);
  const [replyText, setReplyText] = useState('');
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editText, setEditText] = useState('');
  const [reportingId, setReportingId] = useState<string | null>(null);
  const [reportReason, setReportReason] = useState('Inappropriate content');
  const [reportDetails, setReportDetails] = useState('');
  const [reportNotice, setReportNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const loadComments = async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await engagementApi.listComments(articleId, 1, 100);
      setComments(res.items);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to load comments.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadComments();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [articleId]);

  const canModerate =
    isAdminPlus ||
    (isEditorPlus && Boolean(user?.assigned_district_ids.includes(articleDistrictId)));

  const handlePost = async (event: FormEvent, parentId?: string | null) => {
    event.preventDefault();
    const content = (parentId ? replyText : newContent).trim();
    if (!content) return;
    setBusy(true);
    setError(null);
    try {
      const created = await engagementApi.createComment(articleId, content, parentId);
      setComments((prev) => [...prev, created]);
      onCountChange?.(1);
      if (parentId) {
        setReplyTo(null);
        setReplyText('');
      } else {
        setNewContent('');
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to post comment.');
    } finally {
      setBusy(false);
    }
  };

  const handleEdit = async (commentId: string) => {
    if (!editText.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const updated = await engagementApi.updateComment(commentId, editText.trim());
      setComments((prev) => prev.map((c) => (c.id === commentId ? updated : c)));
      setEditingId(null);
      setEditText('');
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to update comment.');
    } finally {
      setBusy(false);
    }
  };

  const handleDelete = async (commentId: string) => {
    setBusy(true);
    setError(null);
    try {
      const res = await engagementApi.deleteComment(commentId);
      if (res.has_replies) {
        await loadComments();
      } else {
        setComments((prev) => prev.filter((c) => c.id !== commentId));
      }
      onCountChange?.(-1);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to delete comment.');
    } finally {
      setBusy(false);
    }
  };

  const handleReportComment = async (event: FormEvent, commentId: string) => {
    event.preventDefault();
    if (reportReason.trim().length < 3) {
      setError('Please provide a brief reason (min 3 characters).');
      return;
    }
    setBusy(true);
    setError(null);
    setReportNotice(null);
    try {
      await reportsApi.create({
        target_type: 'comment',
        target_id: commentId,
        reason: reportReason.trim(),
        details: reportDetails.trim() || null,
      });
      setReportingId(null);
      setReportDetails('');
      setReportNotice('Comment reported for moderation review.');
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to submit report.');
    } finally {
      setBusy(false);
    }
  };

  const topLevel = comments.filter((c) => !c.parent_id);
  const repliesByParent = new Map<string, CommentItem[]>();
  comments.forEach((c) => {
    if (c.parent_id) {
      const arr = repliesByParent.get(c.parent_id) || [];
      arr.push(c);
      repliesByParent.set(c.parent_id, arr);
    }
  });

  const renderComment = (comment: CommentItem, depth = 0) => {
    const isAuthor = Boolean(user && comment.author && user.id === comment.author.id);
    const children = repliesByParent.get(comment.id) || [];
    return (
      <div
        key={comment.id}
        className={`comment-item ${depth > 0 ? 'comment-reply' : ''}`}
      >
        <div className="comment-meta">
          <strong>{comment.author ? comment.author.full_name : 'Removed user'}</strong>
          <small>{formatDateTime(comment.created_at)}</small>
        </div>
        {editingId === comment.id ? (
          <div className="comment-edit-box">
            <textarea
              rows={2}
              value={editText}
              onChange={(e) => setEditText(e.target.value)}
            />
            <div className="comment-btn-row">
              <button
                type="button"
                className="primary-btn btn-sm"
                disabled={busy}
                onClick={() => void handleEdit(comment.id)}
              >
                Save
              </button>
              <button
                type="button"
                className="outline-btn btn-sm"
                onClick={() => setEditingId(null)}
              >
                Cancel
              </button>
            </div>
          </div>
        ) : (
          <p className={`comment-body ${comment.is_deleted ? 'is-removed' : ''}`}>
            {comment.content}
          </p>
        )}

        {!comment.is_deleted && user && (
          <div className="comment-actions">
            {depth === 0 && (
              <button
                type="button"
                onClick={() => {
                  setReplyTo(replyTo === comment.id ? null : comment.id);
                  setReplyText('');
                }}
              >
                <Reply size={13} /> Reply
              </button>
            )}
            {isAuthor && (
              <button
                type="button"
                onClick={() => {
                  setEditingId(comment.id);
                  setEditText(comment.content);
                }}
              >
                <Edit3 size={13} /> Edit
              </button>
            )}
            {(isAuthor || canModerate) && (
              <button
                type="button"
                className="danger-link"
                disabled={busy}
                onClick={() => void handleDelete(comment.id)}
              >
                <Trash2 size={13} /> Delete
              </button>
            )}
            {!isAuthor && (
              <button
                type="button"
                onClick={() => {
                  setReportingId(reportingId === comment.id ? null : comment.id);
                  setReportDetails('');
                }}
              >
                <Flag size={13} /> Report
              </button>
            )}
          </div>
        )}

        {reportingId === comment.id && (
          <form className="reply-form" onSubmit={(e) => void handleReportComment(e, comment.id)}>
            <select
              aria-label="Comment report reason"
              value={reportReason}
              onChange={(e) => setReportReason(e.target.value)}
            >
              <option value="Inappropriate content">Inappropriate content</option>
              <option value="Spam or promotion">Spam or promotion</option>
              <option value="Harassment or hate speech">Harassment or hate speech</option>
              <option value="Misinformation">Misinformation</option>
            </select>
            <input
              type="text"
              maxLength={400}
              value={reportDetails}
              onChange={(e) => setReportDetails(e.target.value)}
              placeholder="Optional context..."
            />
            <button type="submit" className="primary-btn btn-sm" disabled={busy}>
              Submit Report
            </button>
          </form>
        )}

        {replyTo === comment.id && (
          <form className="reply-form" onSubmit={(e) => void handlePost(e, comment.id)}>
            <input
              type="text"
              required
              maxLength={2000}
              value={replyText}
              onChange={(e) => setReplyText(e.target.value)}
              placeholder="Write a reply..."
            />
            <button type="submit" className="primary-btn btn-sm" disabled={busy}>
              Reply
            </button>
          </form>
        )}

        {children.map((child) => renderComment(child, depth + 1))}
      </div>
    );
  };

  return (
    <section className="comments-section" aria-label="Comments">
      <h3>
        <MessageCircle size={18} /> Discussion ({formatCompactCount(comments.length)})
      </h3>

      {user ? (
        <form className="comment-form" onSubmit={(e) => void handlePost(e, null)}>
          <label className="sr-only" htmlFor="new-comment">
            Add a comment
          </label>
          <textarea
            id="new-comment"
            name="content"
            required
            rows={3}
            maxLength={2000}
            value={newContent}
            onChange={(e) => setNewContent(e.target.value)}
            placeholder="Share your perspective respectfully..."
          />
          <button type="submit" className="primary-btn btn-sm" disabled={busy}>
            <Send size={14} /> Post comment
          </button>
        </form>
      ) : (
        <p className="comment-signin-prompt">
          <Link to="/login">Sign in</Link> to post comments or replies.
        </p>
      )}

      {error && <ErrorBanner message={error} onRetry={() => void loadComments()} />}
      {reportNotice && (
        <div className="success-banner" role="status" aria-live="polite">
          {reportNotice}
        </div>
      )}
      {loading ? (
        <p className="muted-note">Loading discussion...</p>
      ) : topLevel.length === 0 ? (
        <p className="muted-note">No comments yet. Be the first to share a thought.</p>
      ) : (
        <div className="comments-list">{topLevel.map((item) => renderComment(item))}</div>
      )}
    </section>
  );
}
