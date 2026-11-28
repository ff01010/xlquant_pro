import { api } from '@/api/client';

export type ResearchSession = {
  userId: string;
  role: 'admin' | 'user';
  source: 'legacy' | 'local' | 'server';
  returnUrl: string;
};

export async function getResearchSession(): Promise<ResearchSession | null> {
  try {
    const response = await api.get<ResearchSession>('/api/v1/research/session');
    return response.data;
  } catch (error: unknown) {
    const status = typeof error === 'object' && error && 'response' in error
      ? (error.response as { status?: number }).status
      : undefined;
    if (status === 401) return null;
    throw error;
  }
}

export async function exitResearchSession(): Promise<{ returnUrl: string }> {
  const response = await api.post<{ returnUrl: string }>('/api/v1/research/session/exit');
  return response.data;
}

