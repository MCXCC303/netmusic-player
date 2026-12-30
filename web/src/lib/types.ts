export type TrackStatus = 'unpublished' | 'published' | 'withdrawn';
export type Language = 'zh-CN' | 'en';
export type ThemePref = 'system' | 'light' | 'dark';

export interface TrackMetadata {
  title: string;
  artists: string[];
  album: string;
  album_artist: string;
  track_number: string;
  disc_number: string;
  year: string;
  genre: string;
  comment: string;
  duration_seconds: number | null;
  source_duration: number | null;
  format: string;
  codec: string;
  bit_rate: number | null;
  sample_rate: number | null;
  channels: number | null;
}

export interface Track {
  id: number;
  source_path: string;
  source_sha256: string;
  source_size: number | null;
  source_mtime: number | null;
  source_ext: string;
  source_format: string;
  source_codec: string;
  metadata: TrackMetadata;
  status: TrackStatus;
  source_invalid: boolean;
  published_sha256: string | null;
  short_hash: string | null;
  published_ext: string | null;
  duration_seconds: number | null;
  created_at: string;
  updated_at: string;
  published_at: string | null;
  withdrawn_at: string | null;
  expires_at: string | null;
  publish_mode: 'copy' | 'transcode';
  has_cover: boolean;
  cover_url: string | null;
  preview_available: boolean;
  preview_url: string | null;
  public_url: string | null;
}

export interface TrackCounts {
  all: number;
  unpublished: number;
  published: number;
  withdrawn: number;
  source_invalid: number;
}

export interface TracksResponse {
  tracks: Track[];
  counts: TrackCounts;
}

export interface SessionPayload {
  initialized: boolean;
  authenticated: boolean;
  csrf_token: string;
  ui: { language: Language; theme: ThemePref };
  version: string;
}

export interface AddTrackResult {
  added: boolean;
  duplicate: boolean;
  track: Track | null;
  existing_track_id: number | null;
  message: string;
}

export interface CheckError {
  track_id: number | null;
  path: string;
  message: string;
}

export interface CheckResult {
  checked: number;
  skipped_publishing: number[];
  recovered_track_ids: number[];
  invalidated_track_ids: number[];
  removed_track_ids: number[];
  errors: CheckError[];
}

export interface ScanSkipped {
  path: string;
  reason: 'duplicate' | 'unsupported' | 'error';
  existing_track_id: number | null;
  message: string;
}

export interface ScanResult {
  path: string;
  scanned_files: number;
  added_count: number;
  added: Track[];
  skipped_count: number;
  skipped: ScanSkipped[];
  errors: { path: string; message: string }[];
  check: CheckResult;
}

export interface BrowseEntry {
  name: string;
  path: string;
  kind: 'dir' | 'file';
  is_audio: boolean;
  size: number | null;
}

export interface BrowseResponse {
  path: string;
  parent: string | null;
  entries: BrowseEntry[];
}

export interface ArchiveDeleteResult {
  entry_deleted: boolean;
  track: Track | null;
}

export type JobStatus = 'running' | 'completed' | 'cancelled';
export type JobItemStatus = 'queued' | 'running' | 'success' | 'failed' | 'cancelled';
export type JobStage =
  | 'queued'
  | 'verifying'
  | 'copying'
  | 'transcoding'
  | 'hashing'
  | 'finalizing'
  | 'done'
  | 'failed'
  | 'cancelled';

export interface JobTranscode {
  format: 'mp3' | 'flac';
  mp3_bitrate_kbps: number;
  flac_sample_rate_hz: number;
  flac_bits_per_sample: number;
  forced: boolean;
}

export interface JobItem {
  track_id: number;
  title: string;
  source_path?: string | null;
  artist: string;
  status: JobItemStatus;
  stage: JobStage;
  progress: number;
  will_transcode: boolean;
  error: string | null;
  error_code: string | null;
  short_hash: string | null;
}

export interface Job {
  id: string;
  status: JobStatus;
  created_at: string;
  started_at: string;
  finished_at: string | null;
  total: number;
  success_count: number;
  failed_count: number;
  cancelled_count: number;
  cancel_requested: boolean;
  transcode: JobTranscode;
  items: JobItem[];
}

export interface JobsResponse {
  jobs: Job[];
}

export interface TranscodeOverride {
  format?: 'mp3' | 'flac';
  mp3_bitrate_kbps?: number;
  flac_sample_rate_hz?: number;
  flac_bits_per_sample?: number;
}

export interface PrintSection {
  status: 'published' | 'withdrawn';
  template: string;
  text: string;
  track_ids: number[];
}

export interface PrintResult {
  text: string;
  rendered_at: string;
  language: Language;
  templates: { published: string; withdrawn: string };
  sections: PrintSection[];
  included_track_ids: number[];
  excluded: { track_id: number; reason: 'unpublished' | 'not_found' }[];
}

export interface ServerConfig {
  listen_host: string;
  listen_port: number;
  public_ip: string;
}

export interface RetentionConfig {
  days: number;
}

export interface SourceCheckConfig {
  interval_seconds: number;
}

export interface TranscodeConfig {
  format: 'mp3' | 'flac';
  mp3_bitrate_kbps: number;
  flac_sample_rate_hz: number;
  flac_bits_per_sample: 16 | 24;
}

export interface PrintConfig {
  published_template: string;
  withdrawn_template: string;
}

export interface UiConfig {
  language: Language;
  theme: ThemePref;
}

export interface ConfigSections {
  storage: { data_dir: string };
  server: ServerConfig;
  retention: RetentionConfig;
  source_check: SourceCheckConfig;
  transcode: TranscodeConfig;
  print: PrintConfig;
  ui: UiConfig;
}

export interface RuntimeInfo {
  config_dir: string;
  config_file: string;
  data_dir: string;
  db_path: string;
  listen_host: string;
  listen_port: number;
  public_base_url: string;
  restart_required: boolean;
}

export interface SettingsResponse {
  config: ConfigSections;
  runtime: RuntimeInfo;
}

export type SettingsPayload = Partial<Omit<ConfigSections, 'storage'>>;

export interface ApiErrorBody {
  error: { code: string; message: string; details?: unknown };
}
