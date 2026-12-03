import type {
  AdminDashboardStats,
  AdminUser,
  AdminUserListResponse,
  ArticleDetail,
  ArticleStatus,
  ArticleSummary,
  ArticleWorkflowHistory,
  AuthResponse,
  BookmarkItem,
  BookmarkStatusResponse,
  BreakingNewsItem,
  Category,
  CommentDeleteResponse,
  CommentItem,
  District,
  DistrictSubscriptionActionResponse,
  DistrictSubscriptionListResponse,
  EPaperEdition,
  EPaperFileAccess,
  EPaperStatus,
  LikeStatusResponse,
  MediaOut,
  NewsSortOption,
  NotificationItem,
  NotificationListResponse,
  NotificationPreferences,
  PaginatedResponse,
  ReportItem,
  ReportModerationAction,
  ReportStatus,
  ReportTargetType,
  TokenResponse,
  User,
  UserProfile,
  UserReadingAnalytics,
  UserRole,
  ViewTrackResponse,
} from '@/types/api';
import { getOrCreateViewerSession } from '@/lib/format';

const RAW_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? '';
const API_BASE = RAW_BASE.trim().replace(/\/+$/, '').replace(/\/api\/v1$/i, '');
const STORAGE_TOKENS_KEY = 'tnv_auth_tokens';

export interface StoredTokens {
  access_token: string;
  refresh_token: string;
}

export class ApiError extends Error {
  status: number;
  code: string;

  constructor(message: string, status: number, code = 'api_error') {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
  }
}

export function getStoredTokens(): StoredTokens | null {
  try {
    const raw = localStorage.getItem(STORAGE_TOKENS_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<StoredTokens>;
    if (parsed.access_token && parsed.refresh_token) {
      return { access_token: parsed.access_token, refresh_token: parsed.refresh_token };
    }
    return null;
  } catch {
    return null;
  }
}

export function setStoredTokens(tokens: StoredTokens | null): void {
  try {
    if (!tokens) {
      localStorage.removeItem(STORAGE_TOKENS_KEY);
    } else {
      localStorage.setItem(STORAGE_TOKENS_KEY, JSON.stringify(tokens));
    }
  } catch {
    // Ignore storage quota / private mode failures
  }
}

function buildUrl(path: string, params?: Record<string, string | number | boolean | null | undefined>): string {
  const fullPath = `${API_BASE}/api/v1${path.startsWith('/') ? path : `/${path}`}`;
  if (!params) return fullPath;
  const search = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== '') {
      search.set(key, String(value));
    }
  });
  const qs = search.toString();
  return qs ? `${fullPath}?${qs}` : fullPath;
}

async function parseErrorResponse(res: Response): Promise<ApiError> {
  try {
    const body = (await res.json()) as {
      error?: { code?: string; message?: string };
      detail?: string | { msg?: string; loc?: (string | number)[] }[];
    };
    if (body?.error?.message) {
      return new ApiError(body.error.message, res.status, body.error.code || 'api_error');
    }
    if (typeof body?.detail === 'string') {
      return new ApiError(body.detail, res.status, 'http_error');
    }
    if (Array.isArray(body?.detail) && body.detail.length > 0) {
      const first = body.detail[0];
      return new ApiError(first?.msg || 'Validation error.', res.status, 'validation_error');
    }
  } catch {
    // Fall back to HTTP status text
  }
  return new ApiError(res.statusText || `Request failed (${res.status})`, res.status, 'http_error');
}

let refreshPromise: Promise<StoredTokens | null> | null = null;
let onSessionExpiredCallback: (() => void) | null = null;

export function registerSessionExpiredHandler(cb: (() => void) | null): void {
  onSessionExpiredCallback = cb;
}

async function refreshAccessTokenSingleFlight(): Promise<StoredTokens | null> {
  if (refreshPromise) return refreshPromise;

  const current = getStoredTokens();
  if (!current?.refresh_token) return null;

  refreshPromise = (async () => {
    try {
      const res = await fetch(buildUrl('/auth/refresh'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ refresh_token: current.refresh_token }),
      });
      if (!res.ok) {
        setStoredTokens(null);
        onSessionExpiredCallback?.();
        return null;
      }
      const data = (await res.json()) as TokenResponse;
      const updated = {
        access_token: data.access_token,
        refresh_token: data.refresh_token,
      };
      setStoredTokens(updated);
      return updated;
    } catch {
      return null;
    } finally {
      refreshPromise = null;
    }
  })();

  return refreshPromise;
}

export async function apiRequest<T>(
  path: string,
  options: {
    method?: string;
    body?: unknown;
    params?: Record<string, string | number | boolean | null | undefined>;
    headers?: Record<string, string>;
    auth?: boolean | 'optional';
    retryOn401?: boolean;
  } = {}
): Promise<T> {
  const {
    method = 'GET',
    body,
    params,
    headers = {},
    auth = true,
    retryOn401 = true,
  } = options;

  const requestHeaders: Record<string, string> = { ...headers };
  const isFormData = typeof FormData !== 'undefined' && body instanceof FormData;
  if (!isFormData && body !== undefined && !requestHeaders['Content-Type']) {
    requestHeaders['Content-Type'] = 'application/json';
  }

  const useAuth = auth === true || auth === 'optional';
  const tokens = useAuth ? getStoredTokens() : null;
  if (tokens?.access_token) {
    requestHeaders.Authorization = `Bearer ${tokens.access_token}`;
  }

  const res = await fetch(buildUrl(path, params), {
    method,
    headers: requestHeaders,
    body: isFormData ? body : body !== undefined ? JSON.stringify(body) : undefined,
  });

  if (res.status === 401 && useAuth && retryOn401) {
    if (getStoredTokens()?.refresh_token) {
      const refreshed = await refreshAccessTokenSingleFlight();
      if (refreshed?.access_token) {
        return apiRequest<T>(path, {
          ...options,
          retryOn401: false,
        });
      }
    }
    if (auth === 'optional') {
      return apiRequest<T>(path, {
        ...options,
        auth: false,
        retryOn401: false,
      });
    }
  }

  if (!res.ok) {
    throw await parseErrorResponse(res);
  }

  if (res.status === 204) {
    return undefined as T;
  }
  return (await res.json()) as T;
}

// --- Auth & Profile ---

export const authApi = {
  login: (email: string, password: string) =>
    apiRequest<AuthResponse>('/auth/login', {
      method: 'POST',
      body: { email, password },
      auth: false,
    }),
  register: (payload: {
    full_name: string;
    email: string;
    password: string;
    preferred_district_id?: number | null;
    bio?: string | null;
  }) =>
    apiRequest<AuthResponse>('/auth/register', {
      method: 'POST',
      body: payload,
      auth: false,
    }),
  logout: (refresh_token: string) =>
    apiRequest<{ message: string }>('/auth/logout', {
      method: 'POST',
      body: { refresh_token },
    }),
  me: () => apiRequest<User>('/auth/me'),
  changePassword: (current_password: string, new_password: string) =>
    apiRequest<{ message: string }>('/auth/change-password', {
      method: 'POST',
      body: { current_password, new_password },
    }),
};

export const userApi = {
  getProfile: () => apiRequest<UserProfile>('/users/me/profile'),
  updateProfile: (payload: {
    full_name?: string;
    bio?: string | null;
    avatar_url?: string | null;
    preferred_district_id?: number | null;
  }) =>
    apiRequest<UserProfile>('/users/me/profile', {
      method: 'PATCH',
      body: payload,
    }),
  getBookmarks: (page = 1, limit = 12) =>
    apiRequest<PaginatedResponse<BookmarkItem>>('/users/me/bookmarks', {
      params: { page, limit },
    }),
  getAnalytics: () => apiRequest<UserReadingAnalytics>('/users/me/analytics'),
};

// --- Taxonomy ---

export const taxonomyApi = {
  listDistricts: (q?: string, page = 1, limit = 50) =>
    apiRequest<PaginatedResponse<District>>('/districts', {
      params: { q, page, limit },
      auth: false,
    }),
  listCategories: (q?: string, page = 1, limit = 50) =>
    apiRequest<PaginatedResponse<Category>>('/categories', {
      params: { q, page, limit },
      auth: false,
    }),
};

// --- Public News & Articles ---

export const newsApi = {
  list: (params: {
    district?: string | number | null;
    category?: string | number | null;
    q?: string | null;
    author_id?: string | null;
    sort?: NewsSortOption;
    page?: number;
    limit?: number;
  } = {}) =>
    apiRequest<PaginatedResponse<ArticleSummary>>('/news', { params, auth: 'optional' }),
  latest: (params: { district?: string | number | null; category?: string | number | null; page?: number; limit?: number } = {}) =>
    apiRequest<PaginatedResponse<ArticleSummary>>('/news/latest', { params, auth: 'optional' }),
  featured: (limit = 10) =>
    apiRequest<PaginatedResponse<ArticleSummary>>('/news/featured', {
      params: { page: 1, limit },
      auth: 'optional',
    }),
  popular: (params: { district?: string | number | null; category?: string | number | null; sort?: NewsSortOption; page?: number; limit?: number } = {}) =>
    apiRequest<PaginatedResponse<ArticleSummary>>('/news/popular', { params, auth: 'optional' }),
  getBySlug: (slug: string) =>
    apiRequest<ArticleDetail>(`/news/${encodeURIComponent(slug)}`, { auth: 'optional' }),
};

export const articlesApi = {
  create: (payload: {
    title: string;
    description: string;
    content: string;
    district_id: number;
    category_id: number;
    cover_image_url?: string | null;
    video_url?: string | null;
    media_ids?: string[];
    submit_for_review: boolean;
  }) =>
    apiRequest<ArticleDetail>('/articles', {
      method: 'POST',
      body: payload,
    }),
  myArticles: (params: { status?: ArticleStatus; page?: number; limit?: number } = {}) =>
    apiRequest<PaginatedResponse<ArticleSummary>>('/articles/my', { params }),
  getById: (articleId: string) => apiRequest<ArticleDetail>(`/articles/${articleId}`),
  update: (
    articleId: string,
    payload: {
      title?: string;
      description?: string;
      content?: string;
      district_id?: number;
      category_id?: number;
      cover_image_url?: string | null;
      video_url?: string | null;
      media_ids?: string[];
    }
  ) =>
    apiRequest<ArticleDetail>(`/articles/${articleId}`, {
      method: 'PATCH',
      body: payload,
    }),
  archive: (articleId: string) =>
    apiRequest<{ message: string; article_id: string; status: ArticleStatus }>(
      `/articles/${articleId}`,
      { method: 'DELETE' }
    ),
  submit: (articleId: string) =>
    apiRequest<ArticleDetail>(`/articles/${articleId}/submit`, { method: 'POST' }),
  workflow: (articleId: string) =>
    apiRequest<ArticleWorkflowHistory>(`/articles/${articleId}/workflow`),
};

// --- Media Uploads ---

export const mediaApi = {
  upload: (file: File, articleId?: string) => {
    const form = new FormData();
    form.append('file', file);
    if (articleId) form.append('article_id', articleId);
    return apiRequest<MediaOut>('/media/upload', {
      method: 'POST',
      body: form,
    });
  },
  get: (mediaId: string) => apiRequest<MediaOut>(`/media/${mediaId}`),
  delete: (mediaId: string, force = false) =>
    apiRequest<{ media_id: string; deleted: boolean; message: string }>(`/media/${mediaId}`, {
      method: 'DELETE',
      params: force ? { force: true } : undefined,
    }),
};

// --- Engagement (Likes, Bookmarks, Comments, Views) ---

export const engagementApi = {
  like: (articleId: string) =>
    apiRequest<LikeStatusResponse>(`/articles/${articleId}/like`, { method: 'POST' }),
  unlike: (articleId: string) =>
    apiRequest<LikeStatusResponse>(`/articles/${articleId}/like`, { method: 'DELETE' }),
  bookmark: (articleId: string) =>
    apiRequest<BookmarkStatusResponse>(`/articles/${articleId}/bookmark`, { method: 'POST' }),
  unbookmark: (articleId: string) =>
    apiRequest<BookmarkStatusResponse>(`/articles/${articleId}/bookmark`, { method: 'DELETE' }),
  listComments: (articleId: string, page = 1, limit = 50) =>
    apiRequest<PaginatedResponse<CommentItem>>(`/articles/${articleId}/comments`, {
      params: { page, limit },
      auth: false,
    }),
  createComment: (articleId: string, content: string, parent_id?: string | null) =>
    apiRequest<CommentItem>(`/articles/${articleId}/comments`, {
      method: 'POST',
      body: { content, parent_id: parent_id || null },
    }),
  updateComment: (commentId: string, content: string) =>
    apiRequest<CommentItem>(`/comments/${commentId}`, {
      method: 'PATCH',
      body: { content },
    }),
  deleteComment: (commentId: string) =>
    apiRequest<CommentDeleteResponse>(`/comments/${commentId}`, { method: 'DELETE' }),
  trackView: (articleId: string, read_seconds = 0) =>
    apiRequest<ViewTrackResponse>(`/articles/${articleId}/view`, {
      method: 'POST',
      body: { read_seconds },
      headers: { 'X-Viewer-Session': getOrCreateViewerSession() },
    }),
};

// --- Editorial & Admin ---

export const editorApi = {
  listPending: (params: { district_id?: number; category_id?: number; page?: number; limit?: number } = {}) =>
    apiRequest<PaginatedResponse<ArticleSummary>>('/editor/articles/pending', { params }),
  approve: (articleId: string, remarks?: string) =>
    apiRequest<ArticleDetail>(`/editor/articles/${articleId}/approve`, {
      method: 'POST',
      body: remarks ? { remarks } : {},
    }),
  reject: (articleId: string, reason: string) =>
    apiRequest<ArticleDetail>(`/editor/articles/${articleId}/reject`, {
      method: 'POST',
      body: { reason },
    }),
};

export const adminApi = {
  getStats: () => apiRequest<AdminDashboardStats>('/admin/dashboard/stats'),
  listApproved: (params: { district_id?: number; category_id?: number; page?: number; limit?: number } = {}) =>
    apiRequest<PaginatedResponse<ArticleSummary>>('/admin/articles/approved', { params }),
  listFeatured: (page = 1, limit = 20) =>
    apiRequest<PaginatedResponse<ArticleSummary>>('/admin/articles/featured', {
      params: { page, limit },
    }),
  publish: (articleId: string, payload: { bypass_editorial_review?: boolean; reason?: string } = {}) =>
    apiRequest<ArticleDetail>(`/admin/articles/${articleId}/publish`, {
      method: 'POST',
      body: payload,
    }),
  reject: (articleId: string, reason: string) =>
    apiRequest<ArticleDetail>(`/admin/articles/${articleId}/reject`, {
      method: 'POST',
      body: { reason },
    }),
  archive: (articleId: string, reason?: string) =>
    apiRequest<{ message: string; article_id: string; status: ArticleStatus }>(
      `/admin/articles/${articleId}/archive`,
      {
        method: 'POST',
        body: { reason: reason || null },
      }
    ),
  feature: (articleId: string, featured_order?: number | null) =>
    apiRequest<ArticleDetail>(`/admin/articles/${articleId}/feature`, {
      method: 'POST',
      body: featured_order ? { featured_order } : {},
    }),
  unfeature: (articleId: string) =>
    apiRequest<ArticleDetail>(`/admin/articles/${articleId}/feature`, {
      method: 'DELETE',
    }),
  listCategories: (include_inactive = true) =>
    apiRequest<PaginatedResponse<Category>>('/admin/categories', {
      params: { include_inactive, page: 1, limit: 100 },
    }),
  createCategory: (payload: { name: string; slug?: string; description?: string }) =>
    apiRequest<Category>('/admin/categories', {
      method: 'POST',
      body: payload,
    }),
  updateCategory: (
    categoryId: number,
    payload: { name?: string; slug?: string; description?: string | null }
  ) =>
    apiRequest<Category>(`/admin/categories/${categoryId}`, {
      method: 'PATCH',
      body: payload,
    }),
  updateCategoryStatus: (categoryId: number, is_active: boolean) =>
    apiRequest<Category>(`/admin/categories/${categoryId}/status`, {
      method: 'PATCH',
      body: { is_active },
    }),
  listUsers: (params: { role?: UserRole; search?: string; is_active?: boolean; page?: number; limit?: number } = {}) =>
    apiRequest<AdminUserListResponse>('/admin/users', { params }),
  updateUserRole: (userId: string, role: UserRole, reason?: string) =>
    apiRequest<AdminUser>(`/admin/users/${userId}/role`, {
      method: 'PATCH',
      body: { role, reason: reason || null },
    }),
  updateUserStatus: (userId: string, is_active: boolean, reason?: string) =>
    apiRequest<AdminUser>(`/admin/users/${userId}/status`, {
      method: 'PATCH',
      body: { is_active, reason: reason || null },
    }),
  assignEditorDistricts: (userId: string, district_ids: number[]) =>
    apiRequest<AdminUser>(`/admin/users/${userId}/districts`, {
      method: 'PUT',
      body: { district_ids },
    }),
};

// --- Breaking News ---

export const breakingNewsApi = {
  list: (
    arg?:
      | number
      | {
          district_id?: number;
          include_inactive?: boolean;
          is_active?: boolean;
          include_expired?: boolean;
        }
  ) => {
    const params = typeof arg === 'number' ? { district_id: arg } : arg;
    const needsAuth = Boolean(
      params &&
        (params.include_inactive || params.include_expired || params.is_active === false)
    );
    return apiRequest<{ items: BreakingNewsItem[]; total: number }>('/breaking-news', {
      params,
      auth: needsAuth ? true : 'optional',
    });
  },
  create: (payload: {
    headline: string;
    article_id?: string | null;
    district_id?: number | null;
    priority?: number;
    is_active?: boolean;
    expires_at?: string | null;
  }) =>
    apiRequest<BreakingNewsItem>('/breaking-news', {
      method: 'POST',
      body: payload,
    }),
  update: (
    breakingId: string,
    payload: {
      headline?: string;
      district_id?: number | null;
      priority?: number;
      is_active?: boolean;
      expires_at?: string | null;
    }
  ) =>
    apiRequest<BreakingNewsItem>(`/breaking-news/${breakingId}`, {
      method: 'PATCH',
      body: payload,
    }),
};

// --- Content Moderation Reports ---

export const reportsApi = {
  create: (payload: {
    target_type: ReportTargetType;
    target_id: string;
    reason: string;
    details?: string | null;
  }) =>
    apiRequest<ReportItem>('/reports', {
      method: 'POST',
      body: payload,
    }),
  myReports: (params: { status?: ReportStatus; page?: number; limit?: number } = {}) =>
    apiRequest<PaginatedResponse<ReportItem>>('/reports/my', { params }),
  list: (
    params: {
      status?: ReportStatus;
      target_type?: ReportTargetType;
      district_id?: number;
      page?: number;
      limit?: number;
    } = {}
  ) => apiRequest<PaginatedResponse<ReportItem>>('/reports', { params }),
  review: (reportId: string, note?: string | null) =>
    apiRequest<ReportItem>(`/reports/${reportId}/review`, {
      method: 'POST',
      body: note ? { note } : {},
    }),
  resolve: (
    reportId: string,
    payload: {
      decision: 'resolved' | 'dismissed';
      resolution_note: string;
      action?: ReportModerationAction;
    }
  ) =>
    apiRequest<ReportItem>(`/reports/${reportId}/resolve`, {
      method: 'POST',
      body: payload,
    }),
};

// --- Notifications, Subscriptions & Newsletter ---

export const notificationsApi = {
  list: (params: { is_read?: boolean; type?: string; page?: number; limit?: number } = {}) =>
    apiRequest<NotificationListResponse>('/notifications', { params }),
  unreadCount: () => apiRequest<{ unread_count: number }>('/notifications/unread-count'),
  markRead: (notificationId: string) =>
    apiRequest<NotificationItem>(`/notifications/${notificationId}/read`, { method: 'PATCH' }),
  markAllRead: () =>
    apiRequest<{ marked_count: number; unread_count: number; message: string }>(
      '/notifications/read-all',
      { method: 'PATCH' }
    ),
  delete: (notificationId: string) =>
    apiRequest<{ notification_id: string; deleted: boolean; message: string }>(
      `/notifications/${notificationId}`,
      { method: 'DELETE' }
    ),
  getPreferences: () => apiRequest<NotificationPreferences>('/notifications/preferences'),
  updatePreferences: (payload: Partial<Omit<NotificationPreferences, 'updated_at'>>) =>
    apiRequest<NotificationPreferences>('/notifications/preferences', {
      method: 'PATCH',
      body: payload,
    }),
};

export const subscriptionsApi = {
  list: () => apiRequest<DistrictSubscriptionListResponse>('/subscriptions/districts'),
  subscribe: (districtId: number) =>
    apiRequest<DistrictSubscriptionActionResponse>(`/subscriptions/districts/${districtId}`, {
      method: 'POST',
    }),
  unsubscribe: (districtId: number) =>
    apiRequest<DistrictSubscriptionActionResponse>(`/subscriptions/districts/${districtId}`, {
      method: 'DELETE',
    }),
};

export const newsletterApi = {
  subscribe: (payload: { email: string; consent: boolean; district_id?: number | null }) =>
    apiRequest<{ status: string; message: string }>('/newsletter/subscribe', {
      method: 'POST',
      body: payload,
      auth: false,
    }),
  confirm: (token: string) =>
    apiRequest<{ status: string; message: string }>('/newsletter/confirm', {
      params: { token },
      auth: false,
    }),
  unsubscribe: (token: string) =>
    apiRequest<{ status: string; message: string }>('/newsletter/unsubscribe', {
      params: { token },
      auth: false,
    }),
};

// --- E-Paper PDF Editions ---

export const epaperApi = {
  list: (params: {
    status?: EPaperStatus;
    district_id?: number;
    publication_date?: string;
    date_from?: string;
    date_to?: string;
    q?: string;
    page?: number;
    limit?: number;
  } = {}) =>
    apiRequest<PaginatedResponse<EPaperEdition>>('/epaper', {
      params,
      auth: params.status && params.status !== 'published' ? true : 'optional',
    }),
  latest: (district_id?: number) =>
    apiRequest<EPaperEdition>('/epaper/latest', {
      params: district_id ? { district_id } : undefined,
      auth: false,
    }),
  get: (editionId: string) =>
    apiRequest<EPaperEdition>(`/epaper/${editionId}`, { auth: 'optional' }),
  upload: (payload: {
    file: File;
    title: string;
    publication_date: string;
    newspaper_title?: string;
    description?: string;
    edition_number?: string;
    district_id?: number | null;
    publish_immediately?: boolean;
  }) => {
    const form = new FormData();
    form.append('file', payload.file);
    form.append('title', payload.title);
    form.append('publication_date', payload.publication_date);
    if (payload.newspaper_title) form.append('newspaper_title', payload.newspaper_title);
    if (payload.description) form.append('description', payload.description);
    if (payload.edition_number) form.append('edition_number', payload.edition_number);
    if (payload.district_id) form.append('district_id', String(payload.district_id));
    form.append('publish_immediately', String(Boolean(payload.publish_immediately)));
    return apiRequest<EPaperEdition>('/epaper/upload', {
      method: 'POST',
      body: form,
    });
  },
  updateMetadata: (
    editionId: string,
    payload: {
      newspaper_title?: string;
      title?: string;
      description?: string | null;
      publication_date?: string;
      edition_number?: string | null;
      district_id?: number | null;
    }
  ) =>
    apiRequest<EPaperEdition>(`/epaper/${editionId}`, {
      method: 'PATCH',
      body: payload,
    }),
  publish: (editionId: string) =>
    apiRequest<EPaperEdition>(`/epaper/${editionId}/publish`, { method: 'PATCH' }),
  archive: (editionId: string) =>
    apiRequest<EPaperEdition>(`/epaper/${editionId}/archive`, { method: 'PATCH' }),
  delete: (editionId: string, force = false) =>
    apiRequest<{ edition_id: string; deleted: boolean; message: string }>(
      `/epaper/${editionId}`,
      {
        method: 'DELETE',
        params: force ? { force: true } : undefined,
      }
    ),
  getViewUrl: (editionId: string) =>
    apiRequest<EPaperFileAccess>(`/epaper/${editionId}/view`, { auth: 'optional' }),
  getDownloadUrl: (editionId: string) =>
    apiRequest<EPaperFileAccess>(`/epaper/${editionId}/download`, { auth: 'optional' }),
};
