import { useQuery } from '@tanstack/react-query';
import { api } from './client';

/**
 * Collaboration API (ported from VIT Collab Hub). See docs/COLLAB_PORT.md.
 * Types mirror app/collab.py serializers; add endpoint calls here as the
 * backend routes land.
 */

export interface CollabStatus {
  enabled: boolean;
  max_members: number;
}

export type ProjectKind = 'student' | 'faculty';
export type ProjectStatus = 'active' | 'completed' | 'archived';
export type ProjectMemberRole = 'owner' | 'member' | 'mentor';

export interface Project {
  id: string;
  title: string;
  description: string;
  kind: ProjectKind;
  status: ProjectStatus;
  owner_email: string;
  course_code: string | null;
  topic_names: string[];
  required_skills: string[];
  max_members: number;
  join_code: string;
  created_at: string | null;
  member_count?: number;
}

export interface ProjectMember {
  email: string;
  role: ProjectMemberRole;
  joined_at: string;
}

export interface AppNotification {
  id: string;
  kind: string;
  title: string;
  body: string;
  link: string | null;
  read: boolean;
  created_at: string | null;
}

export const collabApi = {
  status: (signal?: AbortSignal) => api.get<CollabStatus>('/collab/status', { signal }).then(r => r.data),
};

/** True once the backend reports COLLAB_ENABLED. False while loading or on error. */
export function useCollabEnabled(): boolean {
  const { data } = useQuery({
    queryKey: ['collab-status'],
    queryFn: ({ signal }) => collabApi.status(signal),
    staleTime: 5 * 60_000,
    retry: false,
  });
  return data?.enabled ?? false;
}
