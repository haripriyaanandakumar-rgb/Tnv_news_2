import { useEffect, useState, type FormEvent, type ReactNode } from 'react';
import { Link, NavLink, useNavigate } from 'react-router-dom';
import {
  ArrowRight,
  Bell,
  Bookmark,
  ChevronDown,
  ChevronRight,
  Eye,
  FileText,
  Flame,
  Home,
  LayoutDashboard,
  LogOut,
  Mail,
  MapPin,
  Newspaper,
  PenLine,
  Search,
  ShieldCheck,
  Sparkles,
  User as UserIcon,
} from 'lucide-react';

import { useAuth } from '@/context/useAuth';
import { useTaxonomy } from '@/context/useTaxonomy';
import { ApiError, breakingNewsApi, newsletterApi, newsApi } from '@/lib/api';
import { formatCompactCount, formatRoleLabel } from '@/lib/format';
import type { ArticleSummary, BreakingNewsItem } from '@/types/api';

type ShellProps = {
  children: ReactNode;
  selectedDistrict: string;
  onDistrict: (district: string) => void;
  selectedCategory?: string;
  onCategory?: (category: string) => void;
  searchQuery?: string;
  onSearch?: (q: string) => void;
};

export function BreakingTicker() {
  const [items, setItems] = useState<BreakingNewsItem[]>([]);
  const [index, setIndex] = useState(0);

  useEffect(() => {
    let active = true;
    breakingNewsApi
      .list()
      .then((res) => {
        if (active) setItems(res.items);
      })
      .catch(() => {
        if (active) setItems([]);
      });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    if (items.length <= 1) return;
    const timer = window.setInterval(() => {
      setIndex((prev) => (prev + 1) % items.length);
    }, 4500);
    return () => window.clearInterval(timer);
  }, [items.length]);

  const current = items[index];
  if (!current) return null;

  return (
    <div className="breaking-ticker" role="region" aria-label="Breaking news">
      <div className="breaking-inner">
        <span className="breaking-badge">BREAKING</span>
        {current.article_id ? (
          <Link
            key={current.id}
            to={`/article/${current.article_id}`}
            className="breaking-headline"
          >
            {current.district ? `[${current.district.name}] ` : ''}
            {current.headline}
          </Link>
        ) : (
          <span key={current.id} className="breaking-headline">
            {current.district ? `[${current.district.name}] ` : ''}
            {current.headline}
          </span>
        )}
      </div>
    </div>
  );
}

export function Logo() {
  return (
    <Link to="/" className="brand">
      <span className="brand-mark">TNV</span>
      <span className="brand-text">
        <strong>TNV News</strong>
        <small>Tamil Nadu’s News Platform</small>
      </span>
    </Link>
  );
}

export function Header({
  searchQuery = '',
  onSearch,
}: {
  searchQuery?: string;
  onSearch?: (q: string) => void;
}) {
  const navigate = useNavigate();
  const { user, unreadCount, isVolunteerPlus, isEditorPlus, isAdminPlus, logout } = useAuth();
  const [darkMode, setDarkMode] = useState<boolean>(() => {
    return localStorage.getItem('theme') === 'dark';
  });

  useEffect(() => {
    const root = document.documentElement;
    if (darkMode) {
      root.classList.add('dark');
      localStorage.setItem('theme', 'dark');
    } else {
      root.classList.remove('dark');
      localStorage.setItem('theme', 'light');
    }
  }, [darkMode]);

  const handleLogout = async () => {
    await logout();
    navigate('/');
  };

  const handleSearchSubmit = (event: FormEvent) => {
    event.preventDefault();
    navigate('/');
  };

  return (
    <header className="topbar">
      <div className="topbar-inner">
        <Logo />
        <nav className="main-nav" aria-label="Primary navigation">
          <NavLink to="/" end>
            <Home size={14} /> Home
          </NavLink>
          <NavLink to="/popular">
            <Flame size={14} /> Popular
          </NavLink>
          <NavLink to="/epaper">
            <Newspaper size={14} /> E-Paper
          </NavLink>
          <NavLink to="/saved">
            <Bookmark size={14} /> Saved
          </NavLink>
          {isVolunteerPlus && (
            <>
              <NavLink to="/write">
                <PenLine size={14} /> Write
              </NavLink>
              <NavLink to="/my-articles">
                <FileText size={14} /> My Articles
              </NavLink>
            </>
          )}
          {isEditorPlus && (
            <NavLink to="/editor">
              <ShieldCheck size={14} /> Editor
            </NavLink>
          )}
          {isAdminPlus && (
            <NavLink to="/admin">
              <LayoutDashboard size={14} /> Admin
            </NavLink>
          )}
        </nav>

        <search className="nav-search">
          <form onSubmit={handleSearchSubmit}>
            <Search size={14} className="nav-search-icon" aria-hidden="true" />
            <input
              type="search"
              name="q"
              value={searchQuery}
              onChange={(e) => onSearch?.(e.target.value)}
              placeholder="Search news, districts..."
              aria-label="Search articles"
              autoCorrect="off"
              autoCapitalize="none"
              spellCheck={false}
            />
          </form>
        </search>

        <div className="top-actions">
          <button
            type="button"
            role="switch"
            aria-checked={darkMode}
            aria-label="Toggle Dark Mode"
            onClick={() => setDarkMode(!darkMode)}
            className={`relative inline-flex h-9 w-[72px] shrink-0 cursor-pointer items-center rounded-full border-[3px] p-1 transition-colors duration-300 focus:outline-none ${
              darkMode ? 'border-[#333842] bg-[#141518]' : 'border-[#f3f4f6] bg-[#cbd0d8]'
            }`}
          >
            <span
              className={`pointer-events-none inline-block h-6 w-6 transform rounded-full bg-[#3875c6] shadow-sm transition-transform duration-300 ease-in-out ${
                darkMode ? 'translate-x-10' : 'translate-x-0'
              }`}
            />
            <span className="pointer-events-none absolute inset-0 flex items-center justify-between px-2">
              <svg
                viewBox="0 0 24 24"
                className={`h-3.5 w-3.5 transition-colors duration-300 ${
                  !darkMode ? 'text-white' : 'text-gray-500'
                }`}
                fill="currentColor"
              >
                <circle cx="12" cy="12" r="4.5" />
                <path
                  stroke="currentColor"
                  strokeWidth="2.2"
                  strokeLinecap="round"
                  d="M12 2.5v2.2M12 19.3v2.2M4.93 4.93l1.55 1.55M17.52 17.52l1.55 1.55M2.5 12h2.2M19.3 12h2.2M4.93 19.07l1.55-1.55M17.52 6.48l1.55-1.55"
                />
              </svg>
              <svg
                viewBox="0 0 24 24"
                className={`h-3.5 w-3.5 transition-colors duration-300 ${
                  darkMode ? 'text-white' : 'text-[#4b515c]'
                }`}
                fill="currentColor"
              >
                <path d="M20.354 15.354A9 9 0 018.646 3.646 9.003 9.003 0 0012 21a9.003 9.003 0 008.354-5.646z" />
              </svg>
            </span>
          </button>

          {user ? (
            <>
              <Link
                to="/notifications"
                className="icon-pill-btn"
                aria-label={`Notifications (${unreadCount} unread)`}
                title="Notifications"
              >
                <Bell size={16} />
                {unreadCount > 0 && <span className="notif-badge">{unreadCount > 99 ? '99+' : unreadCount}</span>}
              </Link>
              <Link to="/profile" className="user-pill" title={`${user.full_name} (${formatRoleLabel(user.role)})`}>
                <UserIcon size={14} />
                <span className="user-pill-name">{user.full_name.split(' ')[0]}</span>
                <small className="role-chip">{formatRoleLabel(user.role)}</small>
              </Link>
              <button
                type="button"
                className="login-btn logout-btn"
                onClick={() => void handleLogout()}
                aria-label="Sign out"
                title="Sign out"
              >
                <LogOut size={14} />
                <span>Logout</span>
              </button>
            </>
          ) : (
            <>
              <Link className="login-btn" to="/login">
                Login
              </Link>
              <Link className="signup-btn" to="/signup">
                Sign Up
              </Link>
            </>
          )}
        </div>
      </div>
    </header>
  );
}

export function CategoryBar({
  selectedCategory = 'All',
  onCategory,
}: {
  selectedCategory?: string;
  onCategory?: (category: string) => void;
}) {
  const navigate = useNavigate();
  const { categories } = useTaxonomy();

  const handleSelect = (category: string) => {
    onCategory?.(category);
    navigate('/');
  };

  return (
    <div className="category-bar">
      <div className="category-inner">
        <button
          type="button"
          className={`category-pill ${selectedCategory === 'All' ? 'is-active' : ''}`}
          onClick={() => handleSelect('All')}
        >
          All
        </button>
        {categories.map((cat) => (
          <button
            key={cat.id}
            type="button"
            className={`category-pill ${
              selectedCategory.toLowerCase() === cat.name.toLowerCase() ? 'is-active' : ''
            }`}
            onClick={() => handleSelect(cat.name)}
          >
            {cat.name}
          </button>
        ))}
      </div>
    </div>
  );
}

export function DistrictSidebar({
  selectedDistrict,
  onDistrict,
}: {
  selectedDistrict: string;
  onDistrict: (district: string) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const navigate = useNavigate();
  const { districts } = useTaxonomy();
  const { user, subscribedDistrictIds } = useAuth();

  const choose = (district: string) => {
    onDistrict(district);
    navigate('/');
  };

  return (
    <aside className="district-sidebar">
      <button
        type="button"
        className="district-toggle"
        aria-expanded={expanded}
        onClick={() => setExpanded((value) => !value)}
      >
        <span>
          <MapPin size={15} /> Tamil Nadu Districts
        </span>
        <ChevronDown size={16} className={expanded ? 'is-open' : ''} />
      </button>
      <div className={`district-body ${expanded ? 'is-open' : ''}`}>
        <ul className="district-list">
          <li>
            <button
              type="button"
              className={selectedDistrict === 'All Districts' ? 'is-active' : ''}
              onClick={() => choose('All Districts')}
            >
              All Districts
            </button>
          </li>
          {districts.map((district) => {
            const isSub = user && subscribedDistrictIds.includes(district.id);
            return (
              <li key={district.id}>
                <button
                  type="button"
                  className={selectedDistrict === district.name ? 'is-active' : ''}
                  onClick={() => choose(district.name)}
                >
                  <span>{district.name}</span>
                  {isSub && <span className="sub-dot" title="Subscribed district alerts" />}
                </button>
              </li>
            );
          })}
        </ul>
        <Link to="/districts" className="view-all-districts">
          View All Districts <ArrowRight size={15} />
        </Link>
      </div>
    </aside>
  );
}

export function PopularPanel() {
  const [popular, setPopular] = useState<ArticleSummary[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    newsApi
      .popular({ limit: 5 })
      .then((res) => {
        if (active) {
          setPopular(res.items);
          setError(null);
        }
      })
      .catch((err) => {
        if (active) {
          setError(err instanceof ApiError ? err.message : 'Unable to load popular news.');
        }
      });
    return () => {
      active = false;
    };
  }, []);

  return (
    <section className="panel">
      <div className="panel-heading">
        <h2>
          <Flame size={18} /> Popular News
        </h2>
        <Link to="/popular" className="panel-link">
          View All <ChevronRight size={14} />
        </Link>
      </div>
      {error ? (
        <p className="panel-status-msg">{error}</p>
      ) : popular.length === 0 ? (
        <p className="panel-status-msg">No published stories ranked yet.</p>
      ) : (
        <div className="popular-list">
          {popular.map((item, idx) => (
            <Link to={`/article/${item.slug}`} className="popular-item" key={item.id}>
              <span className="rank">{idx + 1}</span>
              {item.cover_image_url ? (
                <img src={item.cover_image_url} alt="" />
              ) : (
                <div className="popular-thumb-fallback" aria-hidden="true">
                  TNV
                </div>
              )}
              <div>
                <strong>{item.title}</strong>
                <small>
                  <MapPin size={12} /> {item.district.name}
                  <span>
                    <Eye size={12} /> {formatCompactCount(item.views_count)}
                  </span>
                </small>
              </div>
            </Link>
          ))}
        </div>
      )}
    </section>
  );
}

export function Newsletter() {
  const { districts } = useTaxonomy();
  const [email, setEmail] = useState('');
  const [districtId, setDistrictId] = useState<string>('');
  const [consent, setConsent] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setErrorMsg(null);
    if (!/^\S+@\S+\.\S+$/.test(email.trim())) {
      setErrorMsg('Please enter a valid email address.');
      return;
    }
    if (!consent) {
      setErrorMsg('Please confirm your explicit consent to receive newsletter emails.');
      return;
    }
    setSubmitting(true);
    try {
      const res = await newsletterApi.subscribe({
        email: email.trim(),
        consent: true,
        district_id: districtId ? Number(districtId) : null,
      });
      setSuccessMsg(res.message);
      setEmail('');
      setConsent(false);
    } catch (err) {
      setErrorMsg(
        err instanceof ApiError ? err.message : 'Unable to subscribe right now. Please try again.'
      );
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <section className="panel newsletter">
      <div className="mail-icon">
        <Mail size={20} />
      </div>
      <h2>Subscribe to our Newsletter</h2>
      <p>Get confirmed district &amp; Tamil Nadu news alerts directly in your inbox.</p>
      {successMsg ? (
        <div className="success-message" role="status" aria-live="polite">
          <Sparkles size={16} /> <span>{successMsg}</span>
        </div>
      ) : (
        <form onSubmit={(e) => void submit(e)} aria-label="Newsletter subscription">
          <label className="sr-only" htmlFor="nl-email">
            Email address
          </label>
          <input
            id="nl-email"
            name="email"
            type="email"
            required
            autoComplete="email"
            autoCorrect="off"
            autoCapitalize="none"
            spellCheck={false}
            value={email}
            onChange={(event) => {
              setEmail(event.target.value);
              if (errorMsg) setErrorMsg(null);
            }}
            placeholder="Enter your email address"
          />
          <label className="sr-only" htmlFor="nl-district">
            Optional district filter
          </label>
          <select
            id="nl-district"
            name="district_id"
            value={districtId}
            onChange={(event) => setDistrictId(event.target.value)}
            className="nl-select"
          >
            <option value="">All Tamil Nadu (General)</option>
            {districts.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name} District
              </option>
            ))}
          </select>
          <label className="consent-check" htmlFor="nl-consent">
            <input
              id="nl-consent"
              name="consent"
              type="checkbox"
              checked={consent}
              onChange={(event) => {
                setConsent(event.target.checked);
                if (errorMsg) setErrorMsg(null);
              }}
            />
            <span>I consent to receive confirmation and news emails from TNV News.</span>
          </label>
          {errorMsg && (
            <p className="inline-error" role="alert" aria-live="polite">
              {errorMsg}
            </p>
          )}
          <button className="primary-btn" type="submit" disabled={submitting}>
            {submitting ? 'Submitting...' : 'Subscribe'}
          </button>
        </form>
      )}
    </section>
  );
}

export function Shell({
  children,
  selectedDistrict,
  onDistrict,
  selectedCategory,
  onCategory,
  searchQuery,
  onSearch,
}: ShellProps) {
  return (
    <>
      <div className="sticky-chrome">
        <BreakingTicker />
        <Header searchQuery={searchQuery} onSearch={onSearch} />
        <CategoryBar selectedCategory={selectedCategory} onCategory={onCategory} />
      </div>
      <div className="app-layout">
        <DistrictSidebar selectedDistrict={selectedDistrict} onDistrict={onDistrict} />
        <main className="main-content">{children}</main>
        <aside className="right-rail">
          <PopularPanel />
          <Newsletter />
        </aside>
      </div>
    </>
  );
}
