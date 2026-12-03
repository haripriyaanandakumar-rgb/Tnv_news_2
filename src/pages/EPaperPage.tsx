import { useCallback, useEffect, useState, type ChangeEvent, type FormEvent } from 'react';
import {
  Archive,
  CalendarDays,
  CheckCircle2,
  Download,
  ExternalLink,
  Eye,
  FileText,
  Newspaper,
  Trash2,
  UploadCloud,
  X,
} from 'lucide-react';

import { EmptyState, ErrorBanner } from '@/components';
import { useAuth } from '@/context/useAuth';
import { useTaxonomy } from '@/context/useTaxonomy';
import { ApiError, epaperApi } from '@/lib/api';
import { formatBytes, formatDisplayDate, formatStatusLabel } from '@/lib/format';
import type { EPaperEdition, EPaperFileAccess, EPaperStatus } from '@/types/api';

export function EPaperPage() {
  const { user, isAdminPlus } = useAuth();
  const { districts } = useTaxonomy();

  const [latest, setLatest] = useState<EPaperEdition | null>(null);
  const [editions, setEditions] = useState<EPaperEdition[]>([]);
  const [statusFilter, setStatusFilter] = useState<EPaperStatus | ''>('');
  const [districtFilter, setDistrictFilter] = useState('');
  const [searchQ, setSearchQ] = useState('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Active signed PDF preview state
  const [activePreview, setActivePreview] = useState<EPaperFileAccess | null>(null);

  // Admin PDF upload form state
  const [pdfFile, setPdfFile] = useState<File | null>(null);
  const [title, setTitle] = useState('');
  const [newspaperTitle, setNewspaperTitle] = useState('TNV News');
  const [publicationDate, setPublicationDate] = useState(() =>
    new Date().toISOString().slice(0, 10)
  );
  const [editionNumber, setEditionNumber] = useState('');
  const [editionDistrictId, setEditionDistrictId] = useState('');
  const [description, setDescription] = useState('');
  const [publishImmediately, setPublishImmediately] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);

  const loadEditions = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const isUnfiltered = !statusFilter && !districtFilter && !searchQ.trim();
      const [listRes, latestListRes] = await Promise.all([
        epaperApi.list({
          status: isAdminPlus && statusFilter ? statusFilter : undefined,
          district_id: districtFilter ? Number(districtFilter) : undefined,
          q: searchQ.trim() || undefined,
          limit: 24,
        }),
        isUnfiltered
          ? Promise.resolve(null)
          : epaperApi.list({ status: 'published', limit: 1 }),
      ]);
      setEditions(listRes.items);
      const latestItem = isUnfiltered
        ? (listRes.items.find((item) => item.status === 'published') ?? null)
        : (latestListRes?.items[0] ?? null);
      setLatest(latestItem);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to load E-Paper editions.');
    } finally {
      setLoading(false);
    }
  }, [isAdminPlus, statusFilter, districtFilter, searchQ]);

  useEffect(() => {
    void loadEditions();
  }, [loadEditions, user?.id]);

  const handleFileChange = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0] || null;
    if (file && !file.name.toLowerCase().endsWith('.pdf')) {
      setError('Only .pdf files are supported for E-Paper editions.');
      setPdfFile(null);
      return;
    }
    setError(null);
    setPdfFile(file);
  };

  const handleUpload = async (event: FormEvent) => {
    event.preventDefault();
    if (!pdfFile) {
      setError('Please choose a valid PDF file to upload.');
      return;
    }
    setUploading(true);
    setError(null);
    setNotice(null);
    try {
      const created = await epaperApi.upload({
        file: pdfFile,
        title: title.trim(),
        publication_date: publicationDate,
        newspaper_title: newspaperTitle.trim() || 'TNV News',
        description: description.trim() || undefined,
        edition_number: editionNumber.trim() || undefined,
        district_id: editionDistrictId ? Number(editionDistrictId) : null,
        publish_immediately: publishImmediately,
      });
      setNotice(
        `Uploaded "${created.title}" (${created.page_count ?? '?'} pages, ${formatBytes(
          created.file_size_bytes
        )}).`
      );
      setPdfFile(null);
      setTitle('');
      setEditionNumber('');
      setDescription('');
      setPublishImmediately(false);
      await loadEditions();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to upload E-Paper PDF.');
    } finally {
      setUploading(false);
    }
  };

  const handleOpenView = async (editionId: string) => {
    setError(null);
    try {
      const access = await epaperApi.getViewUrl(editionId);
      setActivePreview(access);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to generate PDF view link.');
    }
  };

  const handleDownload = async (editionId: string) => {
    setError(null);
    try {
      const access = await epaperApi.getDownloadUrl(editionId);
      const anchor = document.createElement('a');
      anchor.href = access.url;
      anchor.download = access.filename;
      anchor.target = '_blank';
      anchor.rel = 'noopener noreferrer';
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to generate PDF download link.');
    }
  };

  const handlePublish = async (id: string) => {
    setError(null);
    setBusyId(id);
    try {
      await epaperApi.publish(id);
      setNotice('E-Paper edition published.');
      await loadEditions();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to publish edition.');
    } finally {
      setBusyId(null);
    }
  };

  const handleArchive = async (id: string) => {
    setError(null);
    setBusyId(id);
    try {
      await epaperApi.archive(id);
      setNotice('E-Paper edition archived.');
      await loadEditions();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to archive edition.');
    } finally {
      setBusyId(null);
    }
  };

  const handleDelete = async (edition: EPaperEdition) => {
    if (confirmDeleteId !== edition.id) {
      setConfirmDeleteId(edition.id);
      return;
    }
    setError(null);
    setBusyId(edition.id);
    try {
      await epaperApi.delete(edition.id, edition.status === 'published');
      setNotice(`Deleted edition "${edition.title}".`);
      setConfirmDeleteId(null);
      if (activePreview?.edition_id === edition.id) setActivePreview(null);
      await loadEditions();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to delete edition.');
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="simple-page">
      <div className="page-heading">
        <div>
          <span className="page-eyebrow">
            <Newspaper size={14} /> Digital E-Paper Archive
          </span>
          <h1>TNV News E-Paper</h1>
        </div>
        <div className="heading-controls">
          <input
            type="search"
            className="inline-select"
            value={searchQ}
            onChange={(e) => setSearchQ(e.target.value)}
            placeholder="Search editions..."
          />
          <select
            aria-label="Filter E-Paper by district"
            className="inline-select"
            value={districtFilter}
            onChange={(e) => setDistrictFilter(e.target.value)}
          >
            <option value="">All Districts</option>
            {districts.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name}
              </option>
            ))}
          </select>
          {isAdminPlus && (
            <select
              aria-label="Filter E-Paper by status"
              className="inline-select"
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value as EPaperStatus | '')}
            >
              <option value="">All Statuses</option>
              <option value="draft">Draft</option>
              <option value="published">Published</option>
              <option value="archived">Archived</option>
            </select>
          )}
        </div>
      </div>

      {error && <ErrorBanner message={error} onRetry={() => void loadEditions()} />}
      {notice && (
        <div className="success-banner" role="status" aria-live="polite">
          {notice}
        </div>
      )}

      {latest && (
        <section className="epaper-spotlight">
          <div>
            <span className="featured-badge">Latest Edition</span>
            <h2>{latest.title}</h2>
            <p className="muted-note">
              {latest.newspaper_title} · {formatDisplayDate(latest.publication_date)}
              {latest.edition_number ? ` · ${latest.edition_number}` : ''}
              {latest.district ? ` · ${latest.district.name}` : ''}
              {' · '}
              {latest.page_count ? `${latest.page_count} pages · ` : ''}
              {formatBytes(latest.file_size_bytes)}
            </p>
            {latest.description && <p>{latest.description}</p>}
          </div>
          <div className="comment-btn-row">
            <button
              type="button"
              className="primary-btn btn-sm"
              onClick={() => void handleOpenView(latest.id)}
            >
              <Eye size={14} /> Read PDF
            </button>
            <button
              type="button"
              className="outline-btn btn-sm"
              onClick={() => void handleDownload(latest.id)}
            >
              <Download size={14} /> Download PDF
            </button>
          </div>
        </section>
      )}

      {isAdminPlus && (
        <section className="admin-card">
          <h2>
            <UploadCloud size={17} /> Upload New E-Paper PDF (Admin)
          </h2>
          <form className="article-form compact-admin-form" onSubmit={(e) => void handleUpload(e)}>
            <div className="form-grid">
              <label htmlFor="ep-title">
                <span className="field-label">
                  Edition title <span className="req-star" aria-hidden="true">*</span>
                </span>
                <input
                  id="ep-title"
                  required
                  minLength={3}
                  maxLength={200}
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  placeholder="Tamil Nadu Morning Edition"
                />
              </label>
              <label htmlFor="ep-date">
                <span className="field-label">
                  Publication date <span className="req-star" aria-hidden="true">*</span>
                </span>
                <input
                  id="ep-date"
                  type="date"
                  required
                  value={publicationDate}
                  onChange={(e) => setPublicationDate(e.target.value)}
                />
              </label>
            </div>

            <div className="form-grid">
              <label htmlFor="ep-paper">
                Newspaper title
                <input
                  id="ep-paper"
                  minLength={2}
                  maxLength={120}
                  value={newspaperTitle}
                  onChange={(e) => setNewspaperTitle(e.target.value)}
                />
              </label>
              <label htmlFor="ep-num">
                Edition / Issue identifier (optional)
                <input
                  id="ep-num"
                  maxLength={60}
                  value={editionNumber}
                  onChange={(e) => setEditionNumber(e.target.value)}
                  placeholder="Vol. 1 No. 12 or Morning"
                />
              </label>
            </div>

            <div className="form-grid">
              <label htmlFor="ep-dist">
                District (optional — notifies that district's subscribers on publish)
                <select
                  id="ep-dist"
                  value={editionDistrictId}
                  onChange={(e) => setEditionDistrictId(e.target.value)}
                >
                  <option value="">Statewide Edition</option>
                  {districts.map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.name}
                    </option>
                  ))}
                </select>
              </label>
              <label htmlFor="ep-file">
                <span className="field-label">
                  PDF File (max 50 MB) <span className="req-star" aria-hidden="true">*</span>
                </span>
                <input
                  id="ep-file"
                  type="file"
                  accept="application/pdf,.pdf"
                  required
                  onChange={handleFileChange}
                />
              </label>
            </div>

            <label htmlFor="ep-desc">
              Edition notes (optional)
              <input
                id="ep-desc"
                maxLength={2000}
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="Highlights in today's digital paper..."
              />
            </label>

            <div className="form-actions">
              <label className="consent-check">
                <input
                  type="checkbox"
                  checked={publishImmediately}
                  onChange={(e) => setPublishImmediately(e.target.checked)}
                />
                <span>Publish immediately after upload</span>
              </label>
              <button type="submit" className="primary-btn btn-sm" disabled={uploading}>
                <UploadCloud size={15} /> {uploading ? 'Uploading PDF...' : 'Upload E-Paper'}
              </button>
            </div>
          </form>
        </section>
      )}

      {activePreview && (
        <section className="admin-card epaper-viewer" aria-label="Signed PDF viewer">
          <div className="panel-heading">
            <h2>
              <FileText size={17} /> {activePreview.title}
            </h2>
            <div className="comment-btn-row">
              <a
                href={activePreview.url}
                target="_blank"
                rel="noopener noreferrer"
                className="outline-btn btn-sm"
              >
                <ExternalLink size={13} /> Open in new tab
              </a>
              <button
                type="button"
                className="outline-btn btn-sm"
                onClick={() => setActivePreview(null)}
              >
                <X size={13} /> Close
              </button>
            </div>
          </div>
          <iframe
            title={`PDF Preview: ${activePreview.title}`}
            src={activePreview.url}
            className="epaper-iframe"
          />
          <small className="muted-note">
            Temporary private access link expires in{' '}
            {Math.round((activePreview.expires_in_seconds ?? 3600) / 60)} minutes. Re-open to refresh.
          </small>
        </section>
      )}

      {loading ? (
        <p className="muted-note">Loading E-Paper archive...</p>
      ) : editions.length === 0 ? (
        <EmptyState
          title="No E-Paper editions published yet"
          text="Published digital newspaper editions will appear here as they are released."
        />
      ) : (
        <div className="admin-card">
          <h2>Editions Archive ({editions.length})</h2>
          {editions.map((ed) => (
            <div className="workflow-row" key={ed.id}>
              <div className="workflow-row-main">
                <div className="badge-row">
                  {isAdminPlus && (
                    <span className={`status-pill status-${ed.status}`}>
                      {formatStatusLabel(ed.status)}
                    </span>
                  )}
                  <span className="muted-note">
                    <CalendarDays size={12} /> {formatDisplayDate(ed.publication_date)}
                  </span>
                  {ed.edition_number && (
                    <span className="category-pill">{ed.edition_number}</span>
                  )}
                  {ed.district && <span className="district-pill">{ed.district.name}</span>}
                </div>
                <strong className="workflow-title">{ed.title}</strong>
                <small className="muted-note">
                  {ed.newspaper_title} · {ed.page_count ? `${ed.page_count} pages · ` : ''}
                  {formatBytes(ed.file_size_bytes)}
                </small>
              </div>
              <div className="workflow-row-actions">
                <button
                  type="button"
                  className="outline-btn btn-sm"
                  onClick={() => void handleOpenView(ed.id)}
                >
                  <Eye size={13} /> View
                </button>
                <button
                  type="button"
                  className="outline-btn btn-sm"
                  onClick={() => void handleDownload(ed.id)}
                >
                  <Download size={13} /> Download
                </button>
                {isAdminPlus && ed.status === 'draft' && (
                  <button
                    type="button"
                    className="primary-btn btn-sm"
                    disabled={busyId === ed.id}
                    onClick={() => void handlePublish(ed.id)}
                  >
                    <CheckCircle2 size={13} /> Publish
                  </button>
                )}
                {isAdminPlus && ed.status !== 'archived' && (
                  <button
                    type="button"
                    className="outline-btn btn-sm"
                    disabled={busyId === ed.id}
                    onClick={() => void handleArchive(ed.id)}
                  >
                    <Archive size={13} /> Archive
                  </button>
                )}
                {isAdminPlus && (
                  <>
                    <button
                      type="button"
                      className="outline-btn btn-sm danger-outline"
                      disabled={busyId === ed.id}
                      onClick={() => void handleDelete(ed)}
                    >
                      <Trash2 size={13} /> {confirmDeleteId === ed.id ? 'Confirm Delete' : 'Delete'}
                    </button>
                    {confirmDeleteId === ed.id && (
                      <button
                        type="button"
                        className="outline-btn btn-sm"
                        onClick={() => setConfirmDeleteId(null)}
                      >
                        Cancel
                      </button>
                    )}
                  </>
                )}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
