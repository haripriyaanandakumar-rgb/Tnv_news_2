import type { ArticleStatus, EPaperStatus, UserRole } from '@/types/api';

export function formatDisplayDate(iso: string | null | undefined): string {
  if (!iso) return 'Draft';
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  return parsed.toLocaleDateString('en-IN', {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
  });
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '—';
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  return parsed.toLocaleString('en-IN', {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export function formatCompactCount(count: number): string {
  if (count >= 1_000_000) return `${(count / 1_000_000).toFixed(1).replace(/\.0$/, '')}M`;
  if (count >= 1_000) return `${(count / 1_000).toFixed(1).replace(/\.0$/, '')}K`;
  return String(count);
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function formatRoleLabel(role: UserRole): string {
  const labels: Record<UserRole, string> = {
    reader: 'Reader',
    volunteer: 'Volunteer',
    editor: 'Editor',
    admin: 'Admin',
    super_admin: 'Super Admin',
  };
  return labels[role] || role;
}

export function formatStatusLabel(status: ArticleStatus | EPaperStatus | string): string {
  const labels: Record<string, string> = {
    draft: 'Draft',
    pending_review: 'Pending Review',
    editor_approved: 'Editor Approved',
    published: 'Published',
    rejected: 'Needs Revision',
    archived: 'Archived',
    open: 'Open',
    under_review: 'Under Review',
    resolved: 'Resolved',
    dismissed: 'Dismissed',
  };
  return labels[status] || status;
}

export function hasRoleAtLeast(role: UserRole | undefined, allowed: UserRole[]): boolean {
  return Boolean(role && allowed.includes(role));
}

export function getOrCreateViewerSession(): string {
  const key = 'tnv_viewer_session';
  try {
    const existing = localStorage.getItem(key);
    if (existing && existing.length >= 16) return existing;
    const generated =
      typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
        ? crypto.randomUUID()
        : `tnv-${Date.now()}-${Math.random().toString(36).slice(2, 12)}`;
    localStorage.setItem(key, generated);
    return generated;
  } catch {
    return 'tnv-anon-session';
  }
}

export const UUID_PATTERN =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
