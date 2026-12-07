export interface Job {
  id: string;
  url: string;
  display_url: string;
  title: string;
  save_dir: string;
  status: "queued" | "running" | "success" | "error" | "cancelled";
  phase: string;
  progress: number;
  details: string;
  error: string;
  outputs: string[];
  size: number;
  logs: string[];
  sources_count: number | null;
  video_tracks: number | null;
  audio_tracks: number | null;
}
export interface Snapshot {
  revision: number;
  jobs: Job[];
  queue_status: "idle" | "running" | "stopping" | "completed" | "stopped";
  warning: string;
}
export interface Bootstrap {
  preferences: { output: string; theme: "light" | "dark" };
  snapshot: Snapshot;
  health: {
    ffmpeg: boolean;
    ffprobe: boolean;
    yt_dlp: string;
    bundled: boolean;
  };
}
export interface Api {
  bootstrap(): Promise<Bootstrap>;
  preferences(patch: Partial<Bootstrap["preferences"]>): Promise<Bootstrap>;
  clipboard(): Promise<string>;
  pickOutput(): Promise<string | null>;
  add(urls: string[]): Promise<Snapshot>;
  start(): Promise<Snapshot>;
  cancel(): Promise<Snapshot>;
  retry(id: string): Promise<Snapshot>;
  remove(id: string): Promise<Snapshot>;
  clear(): Promise<Snapshot>;
  snapshot(): Promise<Snapshot>;
  reveal(id: string, index?: number): Promise<boolean>;
  openOutput(): Promise<boolean>;
  onState(fn: (state: Snapshot) => void): () => void;
  onError(fn: (error: string) => void): () => void;
}
declare global {
  interface Window {
    mtslink?: Api;
  }
}
