import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { Link } from 'react-router-dom';
import {
  BarChart3,
  Bell,
  BellOff,
  CheckCheck,
  Eye,
  EyeOff,
  KeyRound,
  Settings,
  Trash2,
  User as UserIcon,
} from 'lucide-react';

import { EmptyState, ErrorBanner } from '@/components';
import { useAuth } from '@/context/useAuth';
import { useTaxonomy } from '@/context/useTaxonomy';
import { ApiError, authApi, notificationsApi, userApi } from '@/lib/api';
import { formatDateTime, formatRoleLabel } from '@/lib/format';
import type {
  NotificationItem,
  NotificationPreferences,
  UserProfile,
  UserReadingAnalytics,
} from '@/types/api';

export function NotificationsPage() {
  const { user, authLoading, setUnreadCount } = useAuth();
  const [items, setItems] = useState<NotificationItem[]>([]);
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadNotifications = useCallback(async () => {
    if (!user) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const res = await notificationsApi.list({
        is_read: unreadOnly ? false : undefined,
        limit: 50,
      });
      setItems(res.items);
      setUnreadCount(res.unread_count);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to load notifications.');
    } finally {
      setLoading(false);
    }
  }, [user, unreadOnly, setUnreadCount]);

  useEffect(() => {
    if (!authLoading) void loadNotifications();
  }, [authLoading, loadNotifications]);

  if (!authLoading && !user) {
    return (
      <div className="simple-page">
        <EmptyState
          title="Sign in to view your notifications"
          text="Track editorial status updates, district alerts, breaking news, and E-Paper releases."
          actionLabel="Sign in"
          actionTo="/login"
        />
      </div>
    );
  }

  const handleMarkRead = async (id: string) => {
    try {
      const updated = await notificationsApi.markRead(id);
      setItems((prev) => prev.map((n) => (n.id === id ? updated : n)));
      await loadNotifications();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to mark notification as read.');
    }
  };

  const handleMarkAllRead = async () => {
    try {
      await notificationsApi.markAllRead();
      setUnreadCount(0);
      await loadNotifications();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to mark all as read.');
    }
  };

  const handleDelete = async (id: string) => {
    try {
      await notificationsApi.delete(id);
      await loadNotifications();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to delete notification.');
    }
  };

  return (
    <div className="simple-page">
      <div className="page-heading">
        <div>
          <span className="page-eyebrow">
            <Bell size={14} /> Inbox
          </span>
          <h1>Notifications</h1>
        </div>
        <div className="comment-btn-row">
          <button
            type="button"
            className={unreadOnly ? 'primary-btn btn-sm' : 'outline-btn btn-sm'}
            onClick={() => setUnreadOnly((v) => !v)}
          >
            {unreadOnly ? 'Showing Unread' : 'Filter Unread'}
          </button>
          <button
            type="button"
            className="outline-btn btn-sm"
            onClick={() => void handleMarkAllRead()}
          >
            <CheckCheck size={14} /> Mark All Read
          </button>
          <Link to="/profile" className="outline-btn btn-sm">
            <Settings size={14} /> Preferences
          </Link>
        </div>
      </div>

      {error && <ErrorBanner message={error} onRetry={() => void loadNotifications()} />}

      {loading ? (
        <p className="muted-note">Loading notifications...</p>
      ) : items.length === 0 ? (
        <EmptyState
          title="All caught up"
          text={unreadOnly ? 'No unread notifications right now.' : 'You have no notifications yet.'}
        />
      ) : (
        <div className="admin-card">
          {items.map((notif) => (
            <div
              className={`workflow-row ${notif.is_read ? '' : 'notif-unread'}`}
              key={notif.id}
            >
              <div className="workflow-row-main">
                <div className="badge-row">
                  <span className="category-pill">{notif.type.replace(/_/g, ' ')}</span>
                  <small className="muted-note">{formatDateTime(notif.created_at)}</small>
                </div>
                <strong className="workflow-title">{notif.title}</strong>
                <p className="muted-note">{notif.message}</p>
              </div>
              <div className="workflow-row-actions">
                {notif.article_id && (
                  <Link to={`/article/${notif.article_id}`} className="outline-btn btn-sm">
                    Open Article
                  </Link>
                )}
                {!notif.article_id && notif.type.startsWith('epaper') && (
                  <Link to="/epaper" className="outline-btn btn-sm">
                    View E-Paper
                  </Link>
                )}
                {!notif.is_read && (
                  <button
                    type="button"
                    className="primary-btn btn-sm"
                    onClick={() => void handleMarkRead(notif.id)}
                  >
                    Mark Read
                  </button>
                )}
                <button
                  type="button"
                  className="outline-btn btn-sm danger-outline"
                  onClick={() => void handleDelete(notif.id)}
                  aria-label="Delete notification"
                >
                  <Trash2 size={13} />
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export function ProfilePage() {
  const {
    user,
    authLoading,
    refreshUser,
    subscribedDistrictIds,
    toggleDistrictSubscription,
  } = useAuth();
  const { districts } = useTaxonomy();

  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [analytics, setAnalytics] = useState<UserReadingAnalytics | null>(null);
  const [prefs, setPrefs] = useState<NotificationPreferences | null>(null);

  const [fullName, setFullName] = useState('');
  const [bio, setBio] = useState('');
  const [prefDistrictId, setPrefDistrictId] = useState('');

  const [currentPwd, setCurrentPwd] = useState('');
  const [newPwd, setNewPwd] = useState('');
  const [showPasswords, setShowPasswords] = useState(false);
  const [busySubId, setBusySubId] = useState<number | null>(null);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const loadAccountData = useCallback(async () => {
    if (!user) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const [profRes, analyticsRes, prefsRes] = await Promise.all([
        userApi.getProfile(),
        userApi.getAnalytics(),
        notificationsApi.getPreferences(),
      ]);
      setProfile(profRes);
      setFullName(profRes.full_name);
      setBio(profRes.bio || '');
      setPrefDistrictId(
        profRes.preferred_district ? String(profRes.preferred_district.id) : ''
      );
      setAnalytics(analyticsRes);
      setPrefs(prefsRes);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to load account details.');
    } finally {
      setLoading(false);
    }
  }, [user]);

  useEffect(() => {
    if (!authLoading) void loadAccountData();
  }, [authLoading, loadAccountData]);

  if (!authLoading && !user) {
    return (
      <div className="simple-page">
        <EmptyState
          title="Sign in to view your profile"
          text="Manage your profile, district subscriptions, reading analytics, and notification settings."
          actionLabel="Sign in"
          actionTo="/login"
        />
      </div>
    );
  }

  const handleSaveProfile = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setNotice(null);
    try {
      const updated = await userApi.updateProfile({
        full_name: fullName.trim(),
        bio: bio.trim() || null,
        preferred_district_id: prefDistrictId ? Number(prefDistrictId) : null,
      });
      setProfile(updated);
      setNotice('Profile saved.');
      await refreshUser();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to update profile.');
    }
  };

  const handleChangePassword = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setNotice(null);
    if (newPwd.length < 8 || !/[A-Za-z]/.test(newPwd) || !/\d/.test(newPwd)) {
      setError('New password must be at least 8 characters and include both letters and numbers.');
      return;
    }
    try {
      const res = await authApi.changePassword(currentPwd, newPwd);
      setCurrentPwd('');
      setNewPwd('');
      setNotice(`${res.message} Please sign in again on your other active sessions.`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Password change failed.');
    }
  };

  const handleDistrictSubToggle = async (districtId: number) => {
    setError(null);
    setBusySubId(districtId);
    try {
      await toggleDistrictSubscription(districtId);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to update district subscription.');
    } finally {
      setBusySubId(null);
    }
  };

  const handlePrefToggle = async (
    key:
      | 'in_app_enabled'
      | 'email_enabled'
      | 'district_alerts_enabled'
      | 'breaking_news_enabled'
      | 'editorial_updates_enabled',
    value: boolean
  ) => {
    if (!prefs) return;
    setError(null);
    try {
      const updated = await notificationsApi.updatePreferences({ [key]: value });
      setPrefs(updated);
      setNotice('Notification preferences updated.');
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to update preferences.');
    }
  };

  return (
    <div className="simple-page">
      <div className="page-heading">
        <div>
          <span className="page-eyebrow">
            <UserIcon size={14} /> Account &amp; Preferences
          </span>
          <h1>{profile?.full_name || user?.full_name}</h1>
        </div>
        {user && <span className="category-pill">{formatRoleLabel(user.role)}</span>}
      </div>

      {error && <ErrorBanner message={error} onRetry={() => void loadAccountData()} />}
      {notice && (
        <div className="success-banner" role="status" aria-live="polite">
          {notice}
        </div>
      )}

      {loading ? (
        <p className="muted-note">Loading profile &amp; analytics...</p>
      ) : (
        <>
          {analytics && (
            <>
              <div className="admin-stats">
                <div>
                  <span>Articles read</span>
                  <strong>{analytics.total_articles_viewed}</strong>
                  <small>{Math.round(analytics.total_read_seconds / 60)} min total reading time</small>
                </div>
                <div>
                  <span>Saved &amp; Liked</span>
                  <strong>
                    {analytics.total_bookmarks} / {analytics.total_articles_liked}
                  </strong>
                  <small>Bookmarks / Likes</small>
                </div>
                <div>
                  <span>Comments posted</span>
                  <strong>{analytics.total_comments_posted}</strong>
                  <small>
                    <BarChart3 size={12} /> Across {analytics.most_read_districts.length} top districts
                  </small>
                </div>
              </div>

              {(analytics.most_read_districts.length > 0 ||
                analytics.most_read_categories.length > 0 ||
                analytics.recent_reading_activity.length > 0) && (
                <div className="analytics-detail-grid">
                  <div className="admin-card">
                    <h2>Top Topics &amp; Districts</h2>
                    <ul className="analytics-list">
                      {analytics.most_read_districts.slice(0, 4).map((d) => (
                        <li key={`d-${d.district_id}`}>
                          <span>{d.district_name} District</span>
                          <strong>{d.views_count} reads</strong>
                        </li>
                      ))}
                      {analytics.most_read_categories.slice(0, 4).map((c) => (
                        <li key={`c-${c.category_id}`}>
                          <span>{c.category_name}</span>
                          <strong>{c.views_count} reads</strong>
                        </li>
                      ))}
                    </ul>
                  </div>

                  <div className="admin-card">
                    <h2>Recent Reading History</h2>
                    {analytics.recent_reading_activity.length === 0 ? (
                      <p className="muted-note">No reading history recorded yet.</p>
                    ) : (
                      <ul className="analytics-list">
                        {analytics.recent_reading_activity.slice(0, 5).map((item) => (
                          <li key={`${item.article_id}-${item.viewed_at}`}>
                            <Link to={`/article/${item.slug}`}>{item.title}</Link>
                            <small className="muted-note">{item.district_name}</small>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                </div>
              )}
            </>
          )}

          <div className="admin-card">
            <h2>Profile Settings</h2>
            <form className="article-form compact-admin-form" onSubmit={(e) => void handleSaveProfile(e)}>
              <div className="form-grid">
                <label htmlFor="prof-name">
                  Full name
                  <input
                    id="prof-name"
                    required
                    minLength={2}
                    maxLength={120}
                    value={fullName}
                    onChange={(e) => setFullName(e.target.value)}
                  />
                </label>
                <label htmlFor="prof-dist">
                  Preferred district
                  <select
                    id="prof-dist"
                    value={prefDistrictId}
                    onChange={(e) => setPrefDistrictId(e.target.value)}
                  >
                    <option value="">None selected</option>
                    {districts.map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.name}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              <label htmlFor="prof-bio">
                Bio
                <textarea
                  id="prof-bio"
                  rows={2}
                  maxLength={500}
                  value={bio}
                  onChange={(e) => setBio(e.target.value)}
                />
              </label>
              <button type="submit" className="primary-btn btn-sm">
                Save Profile
              </button>
            </form>
          </div>

          {prefs && (
            <div className="admin-card">
              <h2>Notification Preferences</h2>
              <div className="pref-list">
                {(
                  [
                    ['in_app_enabled', 'In-app notifications'],
                    ['email_enabled', 'Email notifications'],
                    ['district_alerts_enabled', 'Subscribed district article & E-Paper alerts'],
                    ['breaking_news_enabled', 'Breaking news alerts'],
                    ['editorial_updates_enabled', 'Editorial & author status updates'],
                  ] as const
                ).map(([key, label]) => (
                  <label className="consent-check" key={key}>
                    <input
                      type="checkbox"
                      checked={prefs[key]}
                      onChange={(e) => void handlePrefToggle(key, e.target.checked)}
                    />
                    <span>{label}</span>
                  </label>
                ))}
              </div>
              <small className="muted-note">
                Essential security notices cannot be disabled by general notification settings.
              </small>
            </div>
          )}

          <div className="admin-card">
            <h2>District Alert Subscriptions ({subscribedDistrictIds.length})</h2>
            <div className="district-checkbox-grid">
              {districts.map((d) => {
                const sub = subscribedDistrictIds.includes(d.id);
                return (
                  <button
                    key={d.id}
                    type="button"
                    className={sub ? 'primary-btn btn-sm' : 'outline-btn btn-sm'}
                    disabled={busySubId === d.id}
                    onClick={() => void handleDistrictSubToggle(d.id)}
                  >
                    {sub ? <BellOff size={12} /> : <Bell size={12} />} {d.name}
                  </button>
                );
              })}
            </div>
          </div>

          <div className="admin-card">
            <h2>
              <KeyRound size={17} /> Change Password
            </h2>
            <form className="compact-form" onSubmit={(e) => void handleChangePassword(e)}>
              <input
                type={showPasswords ? 'text' : 'password'}
                required
                aria-label="Current password"
                autoComplete="current-password"
                value={currentPwd}
                onChange={(e) => setCurrentPwd(e.target.value)}
                placeholder="Current password"
              />
              <input
                type={showPasswords ? 'text' : 'password'}
                required
                minLength={8}
                aria-label="New password"
                autoComplete="new-password"
                value={newPwd}
                onChange={(e) => setNewPwd(e.target.value)}
                placeholder="New password (8+ chars, letter + number)"
              />
              <button
                type="button"
                className="outline-btn btn-sm"
                aria-pressed={showPasswords}
                onClick={() => setShowPasswords((v) => !v)}
              >
                {showPasswords ? <EyeOff size={14} /> : <Eye size={14} />}
                {showPasswords ? 'Hide' : 'Show'}
              </button>
              <button type="submit" className="primary-btn btn-sm">
                Update Password
              </button>
            </form>
            <small className="muted-note">
              Updating your password revokes other active sessions across devices.
            </small>
          </div>
        </>
      )}
    </div>
  );
}
