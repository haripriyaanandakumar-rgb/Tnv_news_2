import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react';

import { TaxonomyContext, type TaxonomyContextValue } from '@/context/useTaxonomy';
import { ApiError, taxonomyApi } from '@/lib/api';
import type { Category, District } from '@/types/api';

export function TaxonomyProvider({ children }: { children: ReactNode }) {
  const [districts, setDistricts] = useState<District[]>([]);
  const [categories, setCategories] = useState<Category[]>([]);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);

  const reloadTaxonomy = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [distRes, catRes] = await Promise.all([
        taxonomyApi.listDistricts(undefined, 1, 50),
        taxonomyApi.listCategories(undefined, 1, 50),
      ]);
      setDistricts(distRes.items);
      setCategories(catRes.items);
    } catch (err) {
      const msg =
        err instanceof ApiError ? err.message : 'Unable to load districts and categories.';
      setError(msg);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void reloadTaxonomy();
  }, [reloadTaxonomy]);

  const value = useMemo<TaxonomyContextValue>(
    () => ({
      districts,
      categories,
      loading,
      error,
      reloadTaxonomy,
    }),
    [districts, categories, loading, error, reloadTaxonomy]
  );

  return <TaxonomyContext.Provider value={value}>{children}</TaxonomyContext.Provider>;
}
