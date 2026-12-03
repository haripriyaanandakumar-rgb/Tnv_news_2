export type UserRole = 'reader' | 'volunteer' | 'editor' | 'admin' | 'super_admin';

export type ArticleStatus =
  | 'draft'
  | 'pending_review'
  | 'editor_approved'
  | 'published'
  | 'rejected'
  | 'archived';

export type MediaType = 'image' | 'video';

export type EPaperStatus = 'draft' | 'published' | 'archived';

export type ReportTargetType = 'article' | 'comment';

export type ReportStatus = 'open' | 'under_review' | 'resolved' | 'dismissed';

export type ReportModerationAction = 'none' | 'delete_comment' | 'archive_article';

export type NewsSortOption = 'latest' | 'oldest' | 'most_viewed' | 'most_liked' | 'popular';

export interface User {
  id: string;
  full_name: string;
  email: string;
  role: UserRole;
  avatar_url: string | null;
  bio: string | null;
  preferred_district_id: number | null;
  is_active: boolean;
  assigned_district_ids: number[];
  created_at: string;
  updated_at: string;
}

export interface TokenResponse {
  access_token: string;
  refresh_token: string;
  token_type: 'bearer';
  expires_in: number;
}

export interface AuthResponse extends TokenResponse {
  user: User;
}

export interface District {
  id: number;
  name: string;
  slug: string;
  published_articles_count: number;
}

export interface Category {
  id: number;
  name: string;
  slug: string;
  description: string | null;
  is_active: boolean;
  published_articles_count: number;
  created_at: string;
  updated_at: string;
}

export interface PaginatedResponse<T> {
  items: T[];
  total: number;
  page: number;
  limit: number;
  pages: number;
}

export interface DistrictBrief {
  id: number;
  name: string;
  slug: string;
}

export interface CategoryBrief {
  id: number;
  name: string;
  slug: string;
}

export interface AuthorBrief {
  id: string;
  full_name: string;
  avatar_url: string | null;
  bio: string | null;
}

export interface ArticleSummary {
  id: string;
  slug: string;
  title: string;
  description: string;
  cover_image_url: string | null;
  video_url: string | null;
  district: DistrictBrief;
  category: CategoryBrief;
  author: AuthorBrief;
  status: ArticleStatus;
  is_featured: boolean;
  featured_order: number | null;
  reading_time_minutes: number;
  views_count: number;
  likes_count: number;
  comments_count: number;
  popularity_score: number;
  is_liked_by_current_user: boolean;
  is_bookmarked_by_current_user: boolean;
  published_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ArticleDetail extends ArticleSummary {
  content: string;
  rejection_reason: string | null;
  editor_reviewed_at: string | null;
}

export interface LikeStatusResponse {
  article_id: string;
  liked: boolean;
  likes_count: number;
}

export interface BookmarkStatusResponse {
  article_id: string;
  bookmarked: boolean;
}

export interface BookmarkItem {
  bookmarked_at: string;
  article: ArticleSummary;
}

export interface CommentAuthor {
  id: string;
  full_name: string;
  avatar_url: string | null;
}

export interface CommentItem {
  id: string;
  article_id: string;
  parent_id: string | null;
  content: string;
  is_deleted: boolean;
  author: CommentAuthor | null;
  created_at: string;
  updated_at: string;
}

export interface CommentDeleteResponse {
  comment_id: string;
  deleted: boolean;
  has_replies: boolean;
}

export interface ViewTrackResponse {
  article_id: string;
  counted: boolean;
  views_count: number;
}

export interface WorkflowActor {
  id: string;
  full_name: string;
  role: UserRole;
}

export interface WorkflowLog {
  id: string;
  article_id: string;
  action: string;
  from_status: ArticleStatus | null;
  to_status: ArticleStatus;
  actor: WorkflowActor;
  note: string | null;
  created_at: string;
}

export interface ArticleWorkflowHistory {
  article_id: string;
  current_status: ArticleStatus;
  logs: WorkflowLog[];
}

export interface MediaOut {
  id: string;
  article_id: string | null;
  uploaded_by: string;
  media_type: MediaType;
  mime_type: string;
  file_size_bytes: number;
  is_public: boolean;
  url: string;
  url_expires_in: number | null;
  created_at: string;
}

export interface AdminUser {
  id: string;
  full_name: string;
  email: string;
  role: UserRole;
  avatar_url: string | null;
  bio: string | null;
  preferred_district_id: number | null;
  is_active: boolean;
  is_anonymized: boolean;
  deactivated_at: string | null;
  assigned_district_ids: number[];
  created_at: string;
  updated_at: string;
}

export interface AdminUserListResponse {
  items: AdminUser[];
  total: number;
  page: number;
  limit: number;
}

export interface AdminDashboardStats {
  total_users: number;
  total_readers: number;
  total_volunteers: number;
  total_editors: number;
  total_admins: number;
  total_super_admins: number;
  total_published_articles: number;
  total_pending_review_articles: number;
  total_editor_approved_articles: number;
  total_rejected_articles: number;
  total_draft_articles: number;
  total_archived_articles: number;
  total_featured_articles: number;
  total_active_categories: number;
  total_districts: number;
}

export interface UserProfile {
  id: string;
  full_name: string;
  email: string;
  role: UserRole;
  avatar_url: string | null;
  bio: string | null;
  preferred_district: DistrictBrief | null;
  is_active: boolean;
  assigned_district_ids: number[];
  created_at: string;
  updated_at: string;
}

export interface UserReadingAnalytics {
  total_articles_viewed: number;
  total_view_events: number;
  total_read_seconds: number;
  total_articles_liked: number;
  total_bookmarks: number;
  total_comments_posted: number;
  most_read_districts: {
    district_id: number;
    district_name: string;
    district_slug: string;
    views_count: number;
  }[];
  most_read_categories: {
    category_id: number;
    category_name: string;
    category_slug: string;
    views_count: number;
  }[];
  daily_activity: {
    date: string;
    views_count: number;
    total_read_seconds: number;
  }[];
  recent_reading_activity: {
    article_id: string;
    slug: string;
    title: string;
    district_name: string;
    category_name: string;
    read_seconds: number;
    viewed_at: string;
  }[];
}

export interface DistrictSubscription {
  id: string;
  district_id: number;
  district_name: string;
  district_slug: string;
  is_active: boolean;
  subscribed_at: string;
}

export interface DistrictSubscriptionListResponse {
  items: DistrictSubscription[];
  total: number;
}

export interface DistrictSubscriptionActionResponse {
  message: string;
  district_id: number;
  district_name: string;
  district_slug: string;
  is_subscribed: boolean;
  subscription: DistrictSubscription | null;
}

export interface NotificationItem {
  id: string;
  type: string;
  title: string;
  message: string;
  article_id: string | null;
  is_read: boolean;
  email_sent: boolean;
  created_at: string;
}

export interface NotificationListResponse extends PaginatedResponse<NotificationItem> {
  unread_count: number;
}

export interface NotificationPreferences {
  in_app_enabled: boolean;
  email_enabled: boolean;
  district_alerts_enabled: boolean;
  breaking_news_enabled: boolean;
  editorial_updates_enabled: boolean;
  updated_at: string | null;
}

export interface BreakingNewsItem {
  id: string;
  headline: string;
  article_id: string | null;
  district: DistrictBrief | null;
  priority: number;
  is_active: boolean;
  expires_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface EPaperEdition {
  id: string;
  newspaper_title: string;
  title: string;
  description: string | null;
  publication_date: string;
  edition_number: string | null;
  district: DistrictBrief | null;
  mime_type: string;
  file_size_bytes: number;
  page_count: number | null;
  pdf_metadata: Record<string, unknown> | null;
  status: EPaperStatus;
  uploaded_by: string;
  published_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface EPaperFileAccess {
  edition_id: string;
  title: string;
  publication_date: string;
  filename: string;
  content_type: string;
  content_disposition: string;
  is_public: boolean;
  url: string;
  expires_in_seconds: number | null;
}

export interface ReportUserBrief {
  id: string;
  full_name: string;
  role?: UserRole | null;
}

export interface ReportTargetSummary {
  article_id: string | null;
  article_slug: string | null;
  article_title: string | null;
  article_status: ArticleStatus | null;
  district_id: number | null;
  district_name: string | null;
  comment_id: string | null;
  comment_content: string | null;
  comment_is_deleted: boolean | null;
  target_author_name: string | null;
}

export interface ReportItem {
  id: string;
  target_type: ReportTargetType;
  article_id: string | null;
  comment_id: string | null;
  reason: string;
  details: string | null;
  status: ReportStatus;
  reporter: ReportUserBrief;
  resolver: ReportUserBrief | null;
  resolution_note: string | null;
  resolved_at: string | null;
  target: ReportTargetSummary;
  created_at: string;
  updated_at: string;
}
