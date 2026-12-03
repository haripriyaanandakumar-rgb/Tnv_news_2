import { useEffect, useState, type ChangeEvent, type FormEvent } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { FilePenLine, ImagePlus, Send, Trash2, UploadCloud } from 'lucide-react';

import { EmptyState, ErrorBanner } from '@/components';
import { useAuth } from '@/context/useAuth';
import { useTaxonomy } from '@/context/useTaxonomy';
import { ApiError, articlesApi, mediaApi } from '@/lib/api';
import { formatBytes } from '@/lib/format';
import type { ArticleStatus, MediaOut } from '@/types/api';

export function WriteArticlePage() {
  const { user, authLoading, isVolunteerPlus } = useAuth();
  const { districts, categories } = useTaxonomy();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const editArticleId = searchParams.get('edit');

  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [content, setContent] = useState('');
  const [districtId, setDistrictId] = useState('');
  const [categoryId, setCategoryId] = useState('');
  const [coverImageUrl, setCoverImageUrl] = useState('');
  const [videoUrl, setVideoUrl] = useState('');
  const [uploadedMedia, setUploadedMedia] = useState<MediaOut[]>([]);
  const [articleStatus, setArticleStatus] = useState<ArticleStatus | null>(null);
  const [rejectionReason, setRejectionReason] = useState<string | null>(null);

  const [loadingEdit, setLoadingEdit] = useState(Boolean(editArticleId));
  const [uploading, setUploading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [submittedState, setSubmittedState] = useState<'draft' | 'pending_review' | null>(null);

  useEffect(() => {
    if (!editArticleId || !user) {
      setLoadingEdit(false);
      setArticleStatus(null);
      setRejectionReason(null);
      return;
    }
    let active = true;
    setLoadingEdit(true);
    articlesApi
      .getById(editArticleId)
      .then((art) => {
        if (!active) return;
        setTitle(art.title);
        setDescription(art.description);
        setContent(art.content);
        setDistrictId(String(art.district.id));
        setCategoryId(String(art.category.id));
        setCoverImageUrl(art.cover_image_url || '');
        setVideoUrl(art.video_url || '');
        setArticleStatus(art.status);
        setRejectionReason(art.rejection_reason);
      })
      .catch((err) => {
        if (active) {
          setErrorMsg(err instanceof ApiError ? err.message : 'Unable to load article for editing.');
        }
      })
      .finally(() => {
        if (active) setLoadingEdit(false);
      });
    return () => {
      active = false;
    };
  }, [editArticleId, user]);

  if (!authLoading && !user) {
    return (
      <div className="simple-page">
        <EmptyState
          title="Sign in to write for TNV News"
          text="Volunteer contributors, editors, and admins can compose and submit local stories."
          actionLabel="Sign in"
          actionTo="/login"
        />
      </div>
    );
  }

  if (!authLoading && user && !isVolunteerPlus) {
    return (
      <div className="simple-page">
        <EmptyState
          title="Volunteer role required"
          text="Your account currently has the Reader role. Ask an administrator to upgrade your account to Volunteer to publish stories."
          actionLabel="Back to Home"
          actionTo="/"
        />
      </div>
    );
  }

  const handleFileUpload = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;

    setUploading(true);
    setErrorMsg(null);
    try {
      const media = await mediaApi.upload(file, editArticleId || undefined);
      setUploadedMedia((prev) => [...prev, media]);
      if (media.media_type === 'image' && !coverImageUrl) {
        setCoverImageUrl(media.url);
      } else if (media.media_type === 'video' && !videoUrl) {
        setVideoUrl(media.url);
      }
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : 'Media upload failed.');
    } finally {
      setUploading(false);
    }
  };

  const handleRemoveMedia = async (mediaItem: MediaOut) => {
    try {
      await mediaApi.delete(mediaItem.id);
      setUploadedMedia((prev) => prev.filter((m) => m.id !== mediaItem.id));
      if (coverImageUrl === mediaItem.url) setCoverImageUrl('');
      if (videoUrl === mediaItem.url) setVideoUrl('');
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : 'Unable to remove uploaded media.');
    }
  };

  const handleSave = async (submitForReview: boolean) => {
    setErrorMsg(null);
    if (title.trim().length < 12) {
      setErrorMsg('Headline must be at least 12 characters.');
      return;
    }
    if (description.trim().length < 40) {
      setErrorMsg('Summary / deck must be at least 40 characters.');
      return;
    }
    if (content.trim().length < 100) {
      setErrorMsg('Full story content must be at least 100 characters.');
      return;
    }
    if (!districtId || !categoryId) {
      setErrorMsg('Please choose both a district and a category.');
      return;
    }

    setSubmitting(true);
    try {
      const mediaIds = uploadedMedia.map((m) => m.id);
      if (editArticleId) {
        await articlesApi.update(editArticleId, {
          title: title.trim(),
          description: description.trim(),
          content: content.trim(),
          district_id: Number(districtId),
          category_id: Number(categoryId),
          cover_image_url: coverImageUrl.trim() || null,
          video_url: videoUrl.trim() || null,
          media_ids: mediaIds.length > 0 ? mediaIds : undefined,
        });
        if (submitForReview) {
          await articlesApi.submit(editArticleId);
        }
      } else {
        await articlesApi.create({
          title: title.trim(),
          description: description.trim(),
          content: content.trim(),
          district_id: Number(districtId),
          category_id: Number(categoryId),
          cover_image_url: coverImageUrl.trim() || null,
          video_url: videoUrl.trim() || null,
          media_ids: mediaIds,
          submit_for_review: submitForReview,
        });
      }
      setSubmittedState(submitForReview ? 'pending_review' : 'draft');
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : 'Unable to save article.');
    } finally {
      setSubmitting(false);
    }
  };

  const onFormSubmit = (event: FormEvent) => {
    event.preventDefault();
    void handleSave(true);
  };

  return (
    <div className="simple-page form-page">
      <div className="page-kicker">
        <FilePenLine size={16} /> Community voices
      </div>
      <h1>{editArticleId ? 'Edit your article' : 'Write for Tamil Nadu.'}</h1>
      <p className="lead">
        Share verified district stories with TNV News editors for two-stage editorial review.
      </p>

      {errorMsg && <ErrorBanner message={errorMsg} />}

      {articleStatus === 'rejected' && rejectionReason && (
        <div className="error-banner" role="alert">
          <div className="error-banner-copy">
            <strong>Needs revision:</strong>
            <span>{rejectionReason}</span>
          </div>
        </div>
      )}

      {submittedState ? (
        <div className="success-card" role="status" aria-live="polite">
          <Send size={22} />
          <h2>
            {submittedState === 'pending_review'
              ? 'Submitted for editorial review.'
              : 'Draft saved safely.'}
          </h2>
          <p>
            {submittedState === 'pending_review'
              ? 'Assigned district editors have been notified and will review your article shortly.'
              : 'You can continue editing or submit it whenever you are ready from My Articles.'}
          </p>
          <div className="comment-btn-row">
            <Link to="/my-articles" className="primary-btn">
              Go to My Articles
            </Link>
            <button
              type="button"
              className="outline-btn"
              onClick={() => {
                setSubmittedState(null);
                setArticleStatus(null);
                setRejectionReason(null);
                setTitle('');
                setDescription('');
                setContent('');
                setCoverImageUrl('');
                setVideoUrl('');
                setUploadedMedia([]);
                if (editArticleId) navigate('/write', { replace: true });
              }}
            >
              Write another
            </button>
          </div>
        </div>
      ) : loadingEdit ? (
        <p className="muted-note">Loading article draft...</p>
      ) : (
        <form className="article-form" onSubmit={onFormSubmit} aria-label="Article submission form">
          <div className="form-grid">
            <label htmlFor="art-title">
              <span className="field-label">
                Headline (min 12 chars) <span className="req-star" aria-hidden="true">*</span>
              </span>
              <input
                id="art-title"
                name="title"
                required
                minLength={12}
                maxLength={200}
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="Give your story a clear, accurate headline"
              />
            </label>
            <label htmlFor="art-district">
              <span className="field-label">
                District <span className="req-star" aria-hidden="true">*</span>
              </span>
              <select
                id="art-district"
                name="district_id"
                required
                value={districtId}
                onChange={(e) => setDistrictId(e.target.value)}
              >
                <option value="" disabled>
                  Select district
                </option>
                {districts.map((district) => (
                  <option key={district.id} value={district.id}>
                    {district.name}
                  </option>
                ))}
              </select>
            </label>
          </div>

          <div className="form-grid">
            <label htmlFor="art-category">
              <span className="field-label">
                Category <span className="req-star" aria-hidden="true">*</span>
              </span>
              <select
                id="art-category"
                name="category_id"
                required
                value={categoryId}
                onChange={(e) => setCategoryId(e.target.value)}
              >
                <option value="" disabled>
                  Select category
                </option>
                {categories.map((cat) => (
                  <option key={cat.id} value={cat.id}>
                    {cat.name}
                  </option>
                ))}
              </select>
            </label>
            <label htmlFor="art-cover-url">
              <span className="field-label">Cover Image URL (or upload below)</span>
              <input
                id="art-cover-url"
                name="cover_image_url"
                type="url"
                value={coverImageUrl}
                onChange={(e) => setCoverImageUrl(e.target.value)}
                placeholder="https://..."
              />
            </label>
          </div>

          <label htmlFor="art-desc">
            <span className="field-label">
              Story summary / deck (min 40 chars) <span className="req-star" aria-hidden="true">*</span>
            </span>
            <textarea
              id="art-desc"
              name="description"
              required
              minLength={40}
              maxLength={1000}
              rows={3}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Summarize the key points of your report..."
            />
          </label>

          <label htmlFor="art-content">
            <span className="field-label">
              Full article body (min 100 chars) <span className="req-star" aria-hidden="true">*</span>
            </span>
            <textarea
              id="art-content"
              name="content"
              required
              minLength={100}
              rows={9}
              value={content}
              onChange={(e) => setContent(e.target.value)}
              placeholder="Write the full report with verified facts, quotes, and local context..."
            />
          </label>

          <div className="upload-box">
            <div className="upload-box-head">
              <strong>
                <ImagePlus size={16} /> Attach image or video
              </strong>
              <small>JPEG/PNG/WebP up to 5 MB • MP4/WebM up to 50 MB</small>
            </div>
            <label className="upload-trigger">
              <UploadCloud size={16} />
              <span>{uploading ? 'Uploading...' : 'Choose image or video file'}</span>
              <input
                type="file"
                accept="image/jpeg,image/png,image/webp,video/mp4,video/webm"
                disabled={uploading}
                onChange={(e) => void handleFileUpload(e)}
                className="sr-only"
              />
            </label>
            {uploadedMedia.length > 0 && (
              <ul className="media-chip-list">
                {uploadedMedia.map((m) => (
                  <li key={m.id}>
                    <span>
                      {m.media_type.toUpperCase()} · {formatBytes(m.file_size_bytes)}
                    </span>
                    <button
                      type="button"
                      onClick={() => void handleRemoveMedia(m)}
                      aria-label="Remove uploaded media"
                    >
                      <Trash2 size={14} />
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div className="form-actions">
            <span>All articles require editorial &amp; publisher approval before going live.</span>
            <div className="comment-btn-row">
              <button
                type="button"
                className="outline-btn"
                disabled={submitting || uploading}
                onClick={() => void handleSave(false)}
              >
                Save as Draft
              </button>
              <button className="primary-btn" type="submit" disabled={submitting || uploading}>
                {submitting ? 'Submitting...' : 'Submit for Review'} <Send size={16} />
              </button>
            </div>
          </div>
        </form>
      )}
    </div>
  );
}
