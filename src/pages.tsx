import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom';
import {
  ArrowLeft,
  Bell,
  BellOff,
  Bookmark,
  BookmarkCheck,
  CalendarDays,
  Clock,
  Eye,
  Flag,
  Heart,
  MapPin,
  MessageCircle,
  Share2,
} from 'lucide-react';

import {
  ArticleCard,
  ArticleCover,
  CommentSection,
  EmptyState,
  ErrorBanner,
  Featured,
  LoadingGrid,
  SectionTitle,
} from '@/components';
import { useAuth } from '@/context/useAuth';
import { useTaxonomy } from '@/context/useTaxonomy';
import { ApiError, articlesApi, engagementApi, newsApi, reportsApi, userApi } from '@/lib/api';
import {
  UUID_PATTERN,
  formatCompactCount,
  formatDisplayDate,
  formatStatusLabel,
} from '@/lib/format';
import type { ArticleDetail, ArticleSummary, NewsSortOption } from '@/types/api';

function useEngagementMutations(
  onUpdateItem: (articleId: string, patch: Partial<ArticleSummary>) => void
) {
  const { user } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [actionError, setActionError] = useState<string | null>(null);
  const [pendingIds, setPendingIds] = useState<Record<string, boolean>>({});

  const toggleLike = async (article: ArticleSummary) => {
    if (!user) {
      navigate('/login', { state: { from: location.pathname } });
      return;
    }
    if (pendingIds[`like:${article.id}`]) return;
    setPendingIds((prev) => ({ ...prev, [`like:${article.id}`]: true }));
    setActionError(null);
    const wasLiked = article.is_liked_by_current_user;
    try {
      const res = wasLiked
        ? await engagementApi.unlike(article.id)
        : await engagementApi.like(article.id);
      onUpdateItem(article.id, {
        is_liked_by_current_user: res.liked,
        likes_count: res.likes_count,
      });
    } catch (err) {
      setActionError(err instanceof ApiError ? err.message : 'Unable to update like.');
    } finally {
      setPendingIds((prev) => {
        const next = { ...prev };
        delete next[`like:${article.id}`];
        return next;
      });
    }
  };

  const toggleSave = async (article: ArticleSummary) => {
    if (!user) {
      navigate('/login', { state: { from: location.pathname } });
      return;
    }
    if (pendingIds[`save:${article.id}`]) return;
    setPendingIds((prev) => ({ ...prev, [`save:${article.id}`]: true }));
    setActionError(null);
    const wasSaved = article.is_bookmarked_by_current_user;
    try {
      const res = wasSaved
        ? await engagementApi.unbookmark(article.id)
        : await engagementApi.bookmark(article.id);
      onUpdateItem(article.id, {
        is_bookmarked_by_current_user: res.bookmarked,
      });
    } catch (err) {
      setActionError(err instanceof ApiError ? err.message : 'Unable to update bookmark.');
    } finally {
      setPendingIds((prev) => {
        const next = { ...prev };
        delete next[`save:${article.id}`];
        return next;
      });
    }
  };

  return { toggleLike, toggleSave, actionError };
}

type HomeProps = {
  selectedDistrict: string;
  selectedCategory: string;
  searchQuery?: string;
  onResetFilters?: () => void;
};

export function HomePage({
  selectedDistrict,
  selectedCategory,
  searchQuery = '',
  onResetFilters,
}: HomeProps) {
  const { user } = useAuth();
  const [featured, setFeatured] = useState<ArticleSummary[]>([]);
  const [articles, setArticles] = useState<ArticleSummary[]>([]);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const isDefaultView =
    selectedDistrict === 'All Districts' &&
    selectedCategory === 'All' &&
    !searchQuery.trim();

  const patchItem = useCallback((articleId: string, patch: Partial<ArticleSummary>) => {
    setArticles((prev) => prev.map((a) => (a.id === articleId ? { ...a, ...patch } : a)));
    setFeatured((prev) => prev.map((a) => (a.id === articleId ? { ...a, ...patch } : a)));
  }, []);

  const { toggleLike, toggleSave, actionError } = useEngagementMutations(patchItem);

  const loadFeed = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [feedRes, featRes] = await Promise.all([
        newsApi.list({
          district: selectedDistrict !== 'All Districts' ? selectedDistrict : undefined,
          category: selectedCategory !== 'All' ? selectedCategory : undefined,
          q: searchQuery.trim() || undefined,
          sort: 'latest',
          page,
          limit: 12,
        }),
        isDefaultView && page === 1
          ? newsApi.featured(8)
          : Promise.resolve({ items: [] as ArticleSummary[], total: 0, page: 1, limit: 8, pages: 0 }),
      ]);
      setArticles(feedRes.items);
      setTotalPages(feedRes.pages);
      if (isDefaultView && page === 1) {
        setFeatured(featRes.items);
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to load published news.');
    } finally {
      setLoading(false);
    }
  }, [selectedDistrict, selectedCategory, searchQuery, page, isDefaultView]);

  useEffect(() => {
    setPage(1);
  }, [selectedDistrict, selectedCategory, searchQuery]);

  useEffect(() => {
    void loadFeed();
  }, [loadFeed, user?.id]);

  const findArticle = (id: string) =>
    articles.find((a) => a.id === id) || featured.find((a) => a.id === id);

  return (
    <>
      {isDefaultView && page === 1 && featured.length > 0 && (
        <Featured
          items={featured}
          onSave={(id) => {
            const target = findArticle(id);
            if (target) void toggleSave(target);
          }}
        />
      )}

      <SectionTitle
        title={
          selectedCategory !== 'All'
            ? `${selectedCategory} News`
            : selectedDistrict === 'All Districts'
              ? 'Latest Articles'
              : `${selectedDistrict} Stories`
        }
      />

      {(error || actionError) && (
        <ErrorBanner message={error || actionError || ''} onRetry={() => void loadFeed()} />
      )}

      {loading ? (
        <LoadingGrid />
      ) : articles.length === 0 ? (
        <div className="empty-state">
          <div className="empty-icon">
            <Eye size={22} />
          </div>
          <h2>No published stories found</h2>
          <p>
            Try another district, category, or search term — or check back as editors publish new reports.
          </p>
          {!isDefaultView && onResetFilters ? (
            <button type="button" className="primary-btn" onClick={onResetFilters}>
              Clear filters
            </button>
          ) : (
            <Link to="/articles" className="primary-btn">
              Browse Archive
            </Link>
          )}
        </div>
      ) : (
        <>
          <div className="article-grid">
            {articles.map((article) => (
              <ArticleCard
                key={article.id}
                article={article}
                onSave={(id) => {
                  const target = findArticle(id);
                  if (target) void toggleSave(target);
                }}
                onLike={(id) => {
                  const target = findArticle(id);
                  if (target) void toggleLike(target);
                }}
              />
            ))}
          </div>
          {totalPages > 1 && (
            <div className="pagination-row">
              <button
                type="button"
                className="outline-btn"
                disabled={page <= 1}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
              >
                Previous
              </button>
              <span className="muted-note">
                Page {page} of {totalPages}
              </span>
              <button
                type="button"
                className="outline-btn"
                disabled={page >= totalPages}
                onClick={() => setPage((p) => p + 1)}
              >
                Next
              </button>
            </div>
          )}
        </>
      )}

      <div className="view-all-wrap">
        <Link to="/articles" className="primary-btn">
          View All Articles
        </Link>
      </div>
    </>
  );
}

export function ListingPage({
  title,
  mode,
}: {
  title: string;
  mode: 'latest' | 'popular';
}) {
  const { user } = useAuth();
  const [items, setItems] = useState<ArticleSummary[]>([]);
  const [sort, setSort] = useState<NewsSortOption>(mode === 'popular' ? 'popular' : 'latest');
  const [page, setPage] = useState(1);
  const [total, setTotal] = useState(0);
  const [pages, setPages] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const patchItem = useCallback((articleId: string, patch: Partial<ArticleSummary>) => {
    setItems((prev) => prev.map((a) => (a.id === articleId ? { ...a, ...patch } : a)));
  }, []);

  const { toggleLike, toggleSave, actionError } = useEngagementMutations(patchItem);

  const loadList = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res =
        mode === 'popular'
          ? await newsApi.popular({ sort, page, limit: 12 })
          : await newsApi.list({ sort, page, limit: 12 });
      setItems(res.items);
      setTotal(res.total);
      setPages(res.pages);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to fetch stories.');
    } finally {
      setLoading(false);
    }
  }, [mode, sort, page]);

  useEffect(() => {
    setSort(mode === 'popular' ? 'popular' : 'latest');
    setPage(1);
  }, [mode]);

  useEffect(() => {
    void loadList();
  }, [loadList, user?.id]);

  return (
    <div className="listing-page">
      <div className="page-heading">
        <div>
          <span className="page-eyebrow">TNV Newsroom</span>
          <h1>{title}</h1>
        </div>
        <div className="heading-controls">
          <select
            aria-label="Sort stories"
            value={sort}
            onChange={(e) => {
              setSort(e.target.value as NewsSortOption);
              setPage(1);
            }}
            className="inline-select"
          >
            <option value="latest">Latest</option>
            <option value="popular">Popular (Likes + Comments)</option>
            <option value="most_viewed">Most Viewed</option>
            <option value="most_liked">Most Liked</option>
            <option value="oldest">Oldest</option>
          </select>
          <span className="result-count">{total} stories</span>
        </div>
      </div>

      {(error || actionError) && (
        <ErrorBanner message={error || actionError || ''} onRetry={() => void loadList()} />
      )}

      {loading ? (
        <LoadingGrid />
      ) : items.length > 0 ? (
        <>
          <div className="article-grid">
            {items.map((article) => (
              <ArticleCard
                key={article.id}
                article={article}
                onSave={(id) => {
                  const target = items.find((i) => i.id === id);
                  if (target) void toggleSave(target);
                }}
                onLike={(id) => {
                  const target = items.find((i) => i.id === id);
                  if (target) void toggleLike(target);
                }}
              />
            ))}
          </div>
          {pages > 1 && (
            <div className="pagination-row">
              <button
                type="button"
                className="outline-btn"
                disabled={page <= 1}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
              >
                Previous
              </button>
              <span className="muted-note">
                Page {page} of {pages}
              </span>
              <button
                type="button"
                className="outline-btn"
                disabled={page >= pages}
                onClick={() => setPage((p) => p + 1)}
              >
                Next
              </button>
            </div>
          )}
        </>
      ) : (
        <EmptyState title="No published stories yet" text="Check back soon for new updates from across Tamil Nadu." />
      )}
    </div>
  );
}

export function SavedPage() {
  const { user, authLoading } = useAuth();
  const [items, setItems] = useState<ArticleSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const patchItem = useCallback((articleId: string, patch: Partial<ArticleSummary>) => {
    setItems((prev) => {
      if (patch.is_bookmarked_by_current_user === false) {
        return prev.filter((a) => a.id !== articleId);
      }
      return prev.map((a) => (a.id === articleId ? { ...a, ...patch } : a));
    });
  }, []);

  const { toggleLike, toggleSave, actionError } = useEngagementMutations(patchItem);

  const loadSaved = useCallback(async () => {
    if (!user) {
      setItems([]);
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const res = await userApi.getBookmarks(1, 50);
      setItems(res.items.map((b) => ({ ...b.article, is_bookmarked_by_current_user: true })));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to load saved stories.');
    } finally {
      setLoading(false);
    }
  }, [user]);

  useEffect(() => {
    if (!authLoading) void loadSaved();
  }, [authLoading, loadSaved]);

  if (!authLoading && !user) {
    return (
      <div className="listing-page">
        <EmptyState
          title="Sign in to view your Saved Stories"
          text="Your bookmarks are stored securely in your TNV News account across devices."
          actionLabel="Sign in"
          actionTo="/login"
        />
      </div>
    );
  }

  return (
    <div className="listing-page">
      <div className="page-heading">
        <div>
          <span className="page-eyebrow">Personal Library</span>
          <h1>Saved Stories</h1>
        </div>
        <span className="result-count">{items.length} saved</span>
      </div>

      {(error || actionError) && (
        <ErrorBanner message={error || actionError || ''} onRetry={() => void loadSaved()} />
      )}

      {loading ? (
        <LoadingGrid count={3} />
      ) : items.length ? (
        <div className="article-grid">
          {items.map((article) => (
            <ArticleCard
              key={article.id}
              article={article}
              onSave={(id) => {
                const target = items.find((i) => i.id === id);
                if (target) void toggleSave(target);
              }}
              onLike={(id) => {
                const target = items.find((i) => i.id === id);
                if (target) void toggleLike(target);
              }}
            />
          ))}
        </div>
      ) : (
        <EmptyState
          title="Nothing saved yet"
          text="Bookmark any story while reading and it will appear here."
        />
      )}
    </div>
  );
}

export function DistrictsPage({
  selectedDistrict,
  onDistrict,
}: {
  selectedDistrict: string;
  onDistrict: (district: string) => void;
}) {
  const { user, subscribedDistrictIds, toggleDistrictSubscription } = useAuth();
  const { districts } = useTaxonomy();
  const navigate = useNavigate();
  const [articles, setArticles] = useState<ArticleSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [subBusy, setSubBusy] = useState(false);

  const patchItem = useCallback((articleId: string, patch: Partial<ArticleSummary>) => {
    setArticles((prev) => prev.map((a) => (a.id === articleId ? { ...a, ...patch } : a)));
  }, []);

  const { toggleLike, toggleSave } = useEngagementMutations(patchItem);

  const activeDistrictObj = districts.find((d) => d.name === selectedDistrict);

  const loadDistrictStories = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await newsApi.list({
        district: selectedDistrict !== 'All Districts' ? selectedDistrict : undefined,
        limit: 18,
      });
      setArticles(res.items);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to load district news.');
    } finally {
      setLoading(false);
    }
  }, [selectedDistrict]);

  useEffect(() => {
    void loadDistrictStories();
  }, [loadDistrictStories, user?.id]);

  const handleToggleSub = async () => {
    if (!activeDistrictObj) return;
    if (!user) {
      navigate('/login', { state: { from: '/districts' } });
      return;
    }
    setSubBusy(true);
    try {
      await toggleDistrictSubscription(activeDistrictObj.id);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to update subscription.');
    } finally {
      setSubBusy(false);
    }
  };

  const isSubscribed = Boolean(
    activeDistrictObj && subscribedDistrictIds.includes(activeDistrictObj.id)
  );

  return (
    <div className="listing-page">
      <div className="page-heading">
        <div>
          <span className="page-eyebrow">Explore Tamil Nadu</span>
          <h1>All 38 Districts</h1>
        </div>
        {activeDistrictObj && (
          <button
            type="button"
            className={isSubscribed ? 'primary-btn btn-sm' : 'outline-btn btn-sm'}
            disabled={subBusy}
            onClick={() => void handleToggleSub()}
          >
            {isSubscribed ? <BellOff size={14} /> : <Bell size={14} />}
            {isSubscribed ? `Subscribed to ${activeDistrictObj.name}` : `Subscribe to ${activeDistrictObj.name}`}
          </button>
        )}
      </div>

      <div className="district-directory">
        {districts.map((district) => (
          <button
            type="button"
            className={selectedDistrict === district.name ? 'active' : ''}
            key={district.id}
            onClick={() => onDistrict(selectedDistrict === district.name ? 'All Districts' : district.name)}
          >
            <MapPin size={16} />
            {district.name}
            <span>{district.published_articles_count} stories</span>
          </button>
        ))}
      </div>

      <SectionTitle
        title={selectedDistrict === 'All Districts' ? 'Across Tamil Nadu' : selectedDistrict}
      />
      {error && <ErrorBanner message={error} onRetry={() => void loadDistrictStories()} />}
      {loading ? (
        <LoadingGrid />
      ) : articles.length > 0 ? (
        <div className="article-grid">
          {articles.map((article) => (
            <ArticleCard
              key={article.id}
              article={article}
              onSave={(id) => {
                const target = articles.find((i) => i.id === id);
                if (target) void toggleSave(target);
              }}
              onLike={(id) => {
                const target = articles.find((i) => i.id === id);
                if (target) void toggleLike(target);
              }}
            />
          ))}
        </div>
      ) : (
        <EmptyState
          title="No stories in this district yet"
          text="Choose another district or check back soon."
        />
      )}
    </div>
  );
}

export function ArticlePage() {
  const { id: slugOrId } = useParams();
  const { user } = useAuth();
  const navigate = useNavigate();

  const [article, setArticle] = useState<ArticleDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [shareNote, setShareNote] = useState<string | null>(null);
  const [showReportForm, setShowReportForm] = useState(false);
  const [reportReason, setReportReason] = useState('Misinformation');
  const [reportDetails, setReportDetails] = useState('');
  const [reportBusy, setReportBusy] = useState(false);
  const [reportNotice, setReportNotice] = useState<string | null>(null);
  const [reportError, setReportError] = useState<string | null>(null);

  const loadArticle = useCallback(async () => {
    if (!slugOrId) return;
    setLoading(true);
    setError(null);
    try {
      let data: ArticleDetail;
      if (UUID_PATTERN.test(slugOrId)) {
        data = await articlesApi.getById(slugOrId);
      } else {
        data = await newsApi.getBySlug(slugOrId);
      }
      setArticle(data);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Article could not be loaded.');
    } finally {
      setLoading(false);
    }
  }, [slugOrId]);

  useEffect(() => {
    void loadArticle();
  }, [loadArticle, user?.id]);

  const trackedArticleId = article?.id;
  const trackedArticleStatus = article?.status;

  // Track deduplicated article view once loaded for published articles
  useEffect(() => {
    if (!trackedArticleId || trackedArticleStatus !== 'published') return;
    let active = true;
    engagementApi
      .trackView(trackedArticleId, 0)
      .then((res) => {
        if (active && res.counted) {
          setArticle((prev) => (prev ? { ...prev, views_count: res.views_count } : prev));
        }
      })
      .catch(() => undefined);

    const startTime = Date.now();
    const timer = window.setTimeout(() => {
      const elapsed = Math.min(3600, Math.max(5, Math.round((Date.now() - startTime) / 1000)));
      engagementApi.trackView(trackedArticleId, elapsed).catch(() => undefined);
    }, 15000);

    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [trackedArticleId, trackedArticleStatus]);

  if (loading) {
    return (
      <div className="article-detail">
        <LoadingGrid count={1} />
      </div>
    );
  }

  if (error || !article) {
    return (
      <div className="article-detail">
        <Link to="/" className="back-link">
          <ArrowLeft size={16} /> Back to stories
        </Link>
        <ErrorBanner message={error || 'Article not found.'} onRetry={() => void loadArticle()} />
      </div>
    );
  }

  const handleToggleLike = async () => {
    if (!user) {
      navigate('/login', { state: { from: `/article/${article.slug}` } });
      return;
    }
    try {
      const res = article.is_liked_by_current_user
        ? await engagementApi.unlike(article.id)
        : await engagementApi.like(article.id);
      setArticle((prev) =>
        prev
          ? {
              ...prev,
              is_liked_by_current_user: res.liked,
              likes_count: res.likes_count,
            }
          : prev
      );
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to update like.');
    }
  };

  const handleToggleSave = async () => {
    if (!user) {
      navigate('/login', { state: { from: `/article/${article.slug}` } });
      return;
    }
    try {
      const res = article.is_bookmarked_by_current_user
        ? await engagementApi.unbookmark(article.id)
        : await engagementApi.bookmark(article.id);
      setArticle((prev) =>
        prev ? { ...prev, is_bookmarked_by_current_user: res.bookmarked } : prev
      );
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to update bookmark.');
    }
  };

  const handleShare = async () => {
    try {
      await navigator.clipboard.writeText(window.location.href);
      setShareNote('Link copied!');
      window.setTimeout(() => setShareNote(null), 2500);
    } catch {
      setShareNote(window.location.href);
    }
  };

  const handleReportArticle = async (event: FormEvent) => {
    event.preventDefault();
    if (!user) {
      navigate('/login', { state: { from: `/article/${article.slug}` } });
      return;
    }
    setReportBusy(true);
    setReportError(null);
    setReportNotice(null);
    try {
      await reportsApi.create({
        target_type: 'article',
        target_id: article.id,
        reason: reportReason,
        details: reportDetails.trim() || null,
      });
      setShowReportForm(false);
      setReportDetails('');
      setReportNotice('Article reported. Editors and administrators will review it.');
    } catch (err) {
      setReportError(err instanceof ApiError ? err.message : 'Unable to submit report.');
    } finally {
      setReportBusy(false);
    }
  };

  const saved = article.is_bookmarked_by_current_user;
  const paragraphs = article.content.split(/\n{2,}|\r\n\r\n/).filter((p) => p.trim().length > 0);

  return (
    <article className="article-detail">
      <Link to="/" className="back-link">
        <ArrowLeft size={16} /> Back to stories
      </Link>

      {article.status !== 'published' && (
        <div className="workflow-notice">
          Previewing unpublished status: <strong>{formatStatusLabel(article.status)}</strong>
        </div>
      )}

      <div className="detail-meta">
        <span className="category-pill">{article.category.name}</span>
        <span className="district-pill">
          <MapPin size={12} /> {article.district.name}
        </span>
      </div>

      <h1>{article.title}</h1>
      <p className="detail-deck">{article.description}</p>

      <div className="detail-byline">
        <span className="avatar">{article.author.full_name.charAt(0)}</span>
        <div>
          <strong>{article.author.full_name}</strong>
          <small>
            <CalendarDays size={13} /> {formatDisplayDate(article.published_at || article.created_at)}
            <span>•</span>
            <Clock size={13} /> {article.reading_time_minutes} min read
            <span>•</span>
            <Eye size={13} /> {formatCompactCount(article.views_count)} reads
          </small>
        </div>
        {article.status === 'published' && (
          <button
            type="button"
            className={`outline-btn ${saved ? 'is-saved' : ''}`}
            onClick={() => void handleToggleSave()}
          >
            {saved ? <BookmarkCheck size={16} /> : <Bookmark size={16} />}
            {saved ? 'Saved' : 'Save story'}
          </button>
        )}
      </div>

      <ArticleCover src={article.cover_image_url} alt={article.title} className="detail-image" />

      {article.video_url && (
        <div className="detail-video-wrap">
          <video controls src={article.video_url} className="detail-video" />
        </div>
      )}

      <div className="detail-body">
        {paragraphs.map((para, idx) => (
          <p key={idx}>{para}</p>
        ))}

        {article.status === 'published' && (
          <>
            <div className="detail-actions">
              <button
                type="button"
                className={article.is_liked_by_current_user ? 'is-liked' : ''}
                onClick={() => void handleToggleLike()}
              >
                <Heart
                  size={17}
                  fill={article.is_liked_by_current_user ? 'currentColor' : 'none'}
                />
                {article.likes_count} likes
              </button>
              <span>
                <MessageCircle size={17} /> {article.comments_count} comments
              </span>
              <button type="button" onClick={() => void handleShare()}>
                <Share2 size={17} /> {shareNote || 'Share'}
              </button>
              {(!user || user.id !== article.author.id) && (
                <button
                  type="button"
                  onClick={() => {
                    if (!user) {
                      navigate('/login', { state: { from: `/article/${article.slug}` } });
                      return;
                    }
                    setReportError(null);
                    setShowReportForm((v) => !v);
                  }}
                >
                  <Flag size={17} /> Report
                </button>
              )}
            </div>

            {reportNotice && (
              <div className="success-banner" role="status" aria-live="polite">
                {reportNotice}
              </div>
            )}
            {reportError && <ErrorBanner message={reportError} />}

            {showReportForm && (
              <form
                className="reject-box report-box"
                onSubmit={(e) => void handleReportArticle(e)}
                aria-label="Report article form"
              >
                <div className="form-grid" style={{ width: '100%' }}>
                  <label htmlFor="art-report-reason">
                    Reason
                    <select
                      id="art-report-reason"
                      value={reportReason}
                      onChange={(e) => setReportReason(e.target.value)}
                    >
                      <option value="Misinformation">Misinformation / Unverified claim</option>
                      <option value="Spam or promotion">Spam or promotion</option>
                      <option value="Hate speech or harassment">Hate speech or harassment</option>
                      <option value="Inappropriate content">Inappropriate content</option>
                    </select>
                  </label>
                  <label htmlFor="art-report-details">
                    Details (optional)
                    <input
                      id="art-report-details"
                      type="text"
                      maxLength={500}
                      value={reportDetails}
                      onChange={(e) => setReportDetails(e.target.value)}
                      placeholder="Explain what needs editorial attention..."
                    />
                  </label>
                </div>
                <div className="comment-btn-row">
                  <button type="submit" className="primary-btn btn-sm" disabled={reportBusy}>
                    {reportBusy ? 'Submitting...' : 'Submit Report'}
                  </button>
                  <button
                    type="button"
                    className="outline-btn btn-sm"
                    onClick={() => setShowReportForm(false)}
                  >
                    Cancel
                  </button>
                </div>
              </form>
            )}
          </>
        )}
      </div>

      {article.status === 'published' && (
        <CommentSection
          articleId={article.id}
          articleDistrictId={article.district.id}
          onCountChange={(delta) =>
            setArticle((prev) =>
              prev ? { ...prev, comments_count: Math.max(0, prev.comments_count + delta) } : prev
            )
          }
        />
      )}
    </article>
  );
}
