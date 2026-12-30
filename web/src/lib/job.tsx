import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { api, isApiError } from './api';
import { useI18n } from './i18n';
import { useToast } from './toast';
import type { Job, TranscodeOverride } from './types';

interface StartJobOptions {
  transcode?: TranscodeOverride | null;
  openOverlay?: boolean;
}

interface JobContextValue {
  job: Job | null;
  overlayOpen: boolean;
  pollError: boolean;
  running: boolean;
  startJob: (trackIds: number[], options?: StartJobOptions) => Promise<Job>;
  cancelCurrent: () => Promise<void>;
  openOverlay: () => void;
  closeOverlay: () => void;
  dismissJob: () => void;
  notifyError: (message: string) => void;
}

const JobContext = createContext<JobContextValue | null>(null);

export function JobProvider({ children }: { children: ReactNode }) {
  const { t } = useI18n();
  const toast = useToast();
  const [job, setJob] = useState<Job | null>(null);
  const [overlayOpen, setOverlayOpen] = useState(false);
  const [pollError, setPollError] = useState(false);
  const tRef = useRef(t);
  const toastRef = useRef(toast);
  const notifiedRef = useRef<Set<string>>(new Set());
  tRef.current = t;
  toastRef.current = toast;

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const { jobs } = await api.listJobs();
        if (cancelled) return;
        const active = jobs.find((entry) => entry.status === 'running');
        if (active) {
          setJob(active);
          setOverlayOpen(true);
        }
      } catch {
        /* library surfaces connection errors */
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const jobId = job?.id ?? null;
  const jobStatus = job?.status ?? null;

  useEffect(() => {
    if (!jobId || jobStatus !== 'running') return;
    let cancelled = false;
    let timer: number | undefined;
    const tick = async () => {
      try {
        const next = await api.getJob(jobId);
        if (cancelled) return;
        setPollError(false);
        setJob(next);
        if (next.status === 'running') {
          timer = window.setTimeout(() => void tick(), 400);
        }
      } catch (error) {
        if (cancelled) return;
        if (isApiError(error) && error.status === 404) {
          setJob(null);
          toastRef.current.error(tRef.current('errors.job_not_found'));
          return;
        }
        setPollError(true);
        timer = window.setTimeout(() => void tick(), 1200);
      }
    };
    timer = window.setTimeout(() => void tick(), 400);
    return () => {
      cancelled = true;
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [jobId, jobStatus]);

  useEffect(() => {
    if (!job || job.status === 'running') return;
    if (notifiedRef.current.has(job.id)) return;
    notifiedRef.current.add(job.id);
    if (job.status === 'completed') {
      const message = tRef.current('job.completedToast', {
        ok: job.success_count,
        failed: job.failed_count,
      });
      if (job.failed_count > 0) toastRef.current.info(message);
      else toastRef.current.success(message);
    } else {
      toastRef.current.info(tRef.current('job.cancelledToast'));
    }
  }, [job]);

  const startJob = useCallback(async (trackIds: number[], options: StartJobOptions = {}): Promise<Job> => {
    try {
      const created = await api.createJob(trackIds, options.transcode ?? null);
      setPollError(false);
      setJob(created);
      if (options.openOverlay !== false) setOverlayOpen(true);
      return created;
    } catch (error) {
      if (isApiError(error) && error.code === 'publish_in_progress') {
        const details = error.details as { active_job_id?: string } | undefined;
        let adopted: Job | null = null;
        if (details && typeof details.active_job_id === 'string') {
          try {
            adopted = await api.getJob(details.active_job_id);
          } catch {
            adopted = null;
          }
        }
        if (!adopted) {
          try {
            const { jobs } = await api.listJobs();
            adopted = jobs.find((entry) => entry.status === 'running') ?? null;
          } catch {
            adopted = null;
          }
        }
        if (adopted) {
          setPollError(false);
          setJob(adopted);
          if (options.openOverlay !== false) setOverlayOpen(true);
          toastRef.current.info(tRef.current('job.adopted'));
          return adopted;
        }
      }
      throw error;
    }
  }, []);

  const cancelCurrent = useCallback(async () => {
    if (!job || job.status !== 'running') return;
    try {
      const updated = await api.cancelJob(job.id);
      setJob(updated);
    } catch (error) {
      toastRef.current.error(tRef.current('errors.unknown_error'));
      throw error;
    }
  }, [job]);

  const value = useMemo<JobContextValue>(
    () => ({
      job,
      overlayOpen,
      pollError,
      running: job?.status === 'running',
      startJob,
      cancelCurrent,
      openOverlay: () => setOverlayOpen(true),
      closeOverlay: () => setOverlayOpen(false),
      dismissJob: () => {
        setJob(null);
        setOverlayOpen(false);
      },
      notifyError: (message: string) => toast.error(message),
    }),
    [job, overlayOpen, pollError, startJob, cancelCurrent, toast],
  );

  return <JobContext.Provider value={value}>{children}</JobContext.Provider>;
}

export function useJob(): JobContextValue {
  const ctx = useContext(JobContext);
  if (!ctx) throw new Error('useJob must be used inside JobProvider');
  return ctx;
}
