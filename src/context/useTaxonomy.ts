import { createContext, useContext } from 'react';

import type { Category, District } from '@/types/api';

export interface TaxonomyContextValue {
  districts: District[];
  categories: Category[];
  loading: boolean;
  error: string | null;
  reloadTaxonomy: () => Promise<void>;
}

export const TaxonomyContext = createContext<TaxonomyContextValue | null>(null);

export function useTaxonomy(): TaxonomyContextValue {
  const ctx = useContext(TaxonomyContext);
  if (!ctx) {
    throw new Error('useTaxonomy must be used inside TaxonomyProvider');
  }
  return ctx;
}
