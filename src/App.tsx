import { useState } from 'react';
import { BrowserRouter, Route, Routes } from 'react-router-dom';

import { EmptyState, LoginCard } from '@/components';
import { AuthProvider } from '@/context/AuthContext';
import { TaxonomyProvider } from '@/context/TaxonomyContext';
import { Shell } from '@/layout';
import { ArticlePage, DistrictsPage, HomePage, ListingPage, SavedPage } from '@/pages';
import { AdminPage } from '@/pages/AdminPage';
import { EditorPage } from '@/pages/EditorPage';
import { EPaperPage } from '@/pages/EPaperPage';
import { MyArticlesPage } from '@/pages/MyArticlesPage';
import { NewsletterActionPage } from '@/pages/NewsletterActionPage';
import { NotificationsPage, ProfilePage } from '@/pages/ProfileNotificationsPage';
import { WriteArticlePage } from '@/pages/WriteArticlePage';

function AppContent() {
  const [selectedDistrict, setSelectedDistrict] = useState('All Districts');
  const [selectedCategory, setSelectedCategory] = useState('All');
  const [searchQuery, setSearchQuery] = useState('');

  const resetFilters = () => {
    setSelectedDistrict('All Districts');
    setSelectedCategory('All');
    setSearchQuery('');
  };

  return (
    <Shell
      selectedDistrict={selectedDistrict}
      onDistrict={setSelectedDistrict}
      selectedCategory={selectedCategory}
      onCategory={setSelectedCategory}
      searchQuery={searchQuery}
      onSearch={setSearchQuery}
    >
      <Routes>
        <Route
          path="/"
          element={
            <HomePage
              selectedDistrict={selectedDistrict}
              selectedCategory={selectedCategory}
              searchQuery={searchQuery}
              onResetFilters={resetFilters}
            />
          }
        />
        <Route path="/articles" element={<ListingPage title="Latest Articles" mode="latest" />} />
        <Route path="/popular" element={<ListingPage title="Popular News" mode="popular" />} />
        <Route path="/saved" element={<SavedPage />} />
        <Route
          path="/districts"
          element={
            <DistrictsPage
              selectedDistrict={selectedDistrict}
              onDistrict={setSelectedDistrict}
            />
          }
        />
        <Route path="/article/:id" element={<ArticlePage />} />
        <Route path="/epaper" element={<EPaperPage />} />
        <Route path="/write" element={<WriteArticlePage />} />
        <Route path="/my-articles" element={<MyArticlesPage />} />
        <Route path="/editor" element={<EditorPage />} />
        <Route path="/admin" element={<AdminPage />} />
        <Route path="/notifications" element={<NotificationsPage />} />
        <Route path="/profile" element={<ProfilePage />} />
        <Route path="/newsletter/confirm" element={<NewsletterActionPage mode="confirm" />} />
        <Route
          path="/newsletter/unsubscribe"
          element={<NewsletterActionPage mode="unsubscribe" />}
        />
        <Route path="/login" element={<LoginCard />} />
        <Route path="/signup" element={<LoginCard signup />} />
        <Route
          path="*"
          element={
            <EmptyState
              title="Page not found"
              text="The page you requested could not be found."
            />
          }
        />
      </Routes>
    </Shell>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <TaxonomyProvider>
          <AppContent />
        </TaxonomyProvider>
      </AuthProvider>
    </BrowserRouter>
  );
}
