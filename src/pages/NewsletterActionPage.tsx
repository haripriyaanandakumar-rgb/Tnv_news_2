import { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { CheckCircle2, MailX } from 'lucide-react';

import { ErrorBanner } from '@/components';
import { ApiError, newsletterApi } from '@/lib/api';

export function NewsletterActionPage({ mode }: { mode: 'confirm' | 'unsubscribe' }) {
  const [searchParams] = useSearchParams();
  const token = searchParams.get('token') || '';
  const [status, setStatus] = useState<'loading' | 'success' | 'error'>('loading');
  const [message, setMessage] = useState('');

  useEffect(() => {
    if (!token) {
      setStatus('error');
      setMessage('Missing token parameter in link.');
      return;
    }
    let active = true;
    const req =
      mode === 'confirm'
        ? newsletterApi.confirm(token)
        : newsletterApi.unsubscribe(token);
    req
      .then((res) => {
        if (active) {
          setStatus('success');
          setMessage(res.message);
        }
      })
      .catch((err) => {
        if (active) {
          setStatus('error');
          setMessage(err instanceof ApiError ? err.message : 'Unable to process request.');
        }
      });
    return () => {
      active = false;
    };
  }, [mode, token]);

  return (
    <div className="simple-page">
      {status === 'loading' ? (
        <p className="muted-note">Processing your request...</p>
      ) : status === 'error' ? (
        <ErrorBanner message={message} />
      ) : (
        <div className="success-card" role="status" aria-live="polite">
          {mode === 'confirm' ? <CheckCircle2 size={24} /> : <MailX size={24} />}
          <h2>
            {mode === 'confirm'
              ? 'Newsletter Subscription Confirmed'
              : 'Unsubscribed Successfully'}
          </h2>
          <p>{message}</p>
          <Link to="/" className="primary-btn">
            Return to TNV News
          </Link>
        </div>
      )}
    </div>
  );
}
