export type ActiveMode = "score" | "timer";
export type TimerDirection = "down" | "up";
export type TimerOnFinish = "hold" | "blink" | "score";

export interface ScoreState {
  left: number;
  right: number;
}

export interface TimerState {
  seconds: number;
  duration_sec?: number;
  running: boolean;
  direction?: TimerDirection;
  on_finish?: TimerOnFinish;
}

export interface BoardColors {
  default?: string;
  left?: string;
  right?: string;
}

export interface BoardSettings {
  mode: ActiveMode;
  brightness: number;
  colors?: BoardColors;
}

export interface BoardStateResponse {
  board_id: string;
  seq: number;
  active_mode: ActiveMode;
  score: ScoreState;
  timer: TimerState;
  settings: Partial<BoardSettings> & { brightness: number };
}

export interface TimerPayload {
  seconds?: number;
  duration_sec?: number;
  running?: boolean;
  direction?: TimerDirection;
  on_finish?: TimerOnFinish;
  switch_mode?: boolean;
}

export interface SettingsPayload {
  mode: ActiveMode; // обязательно для /settings, чтобы избежать 422
  brightness: number;
  colors?: BoardColors;
}

interface TelegramWebAppInstance {
  ready?: () => void;
  expand?: () => void;
  initData?: string;
}

declare global {
  interface Window {
    Telegram?: {
      WebApp?: TelegramWebAppInstance;
    };
  }
}

export class ScoreboardRemoteClient {
  private readonly baseUrl: string;
  public readonly boardId: string;
  private socket: WebSocket | null = null;
  private lastSeq = 0;

  constructor(
    baseUrl = "https://scoreboard-khn8.onrender.com",
    boardId?: string
  ) {
    this.baseUrl = baseUrl.replace(/\/+$/, "");
    const queryBoard =
      typeof window !== "undefined"
        ? new URLSearchParams(window.location.search).get("board")
        : null;
    this.boardId = (boardId || queryBoard || "main").trim() || "main";
  }

  public initTelegramWebApp(): void {
    if (typeof window === "undefined") return;
    const tg = window.Telegram?.WebApp;
    tg?.ready?.();
    tg?.expand?.();
  }

  private apiUrl(endpoint: "score" | "timer" | "settings"): string {
    return `${this.baseUrl}/api/boards/${encodeURIComponent(this.boardId)}/${endpoint}`;
  }

  private wsUrl(): string {
    const wsBase = this.baseUrl.replace(/^http(s?):\/\//i, (_, s) =>
      s ? "wss://" : "ws://"
    );
    return `${wsBase}/ws/boards/${encodeURIComponent(this.boardId)}`;
  }

  private async postJson<TPayload>(
    endpoint: "score" | "timer" | "settings",
    payload: TPayload
  ): Promise<BoardStateResponse> {
    const headers: Record<string, string> = {
      "Content-Type": "application/json",
    };
    const initData =
      typeof window !== "undefined" ? window.Telegram?.WebApp?.initData : undefined;
    if (initData) {
      headers["X-Telegram-Init-Data"] = initData;
    }

    const res = await fetch(this.apiUrl(endpoint), {
      method: "POST",
      headers,
      body: JSON.stringify(payload),
    });

    const rawText = await res.text();
    if (!res.ok) {
      throw new Error(`HTTP ${res.status}: ${rawText}`);
    }

    const parsed = JSON.parse(rawText) as BoardStateResponse;
    if (typeof parsed.seq === "number") {
      this.lastSeq = parsed.seq;
    }
    return parsed;
  }

  public setScore(
    left: number,
    right: number,
    switchMode = true
  ): Promise<BoardStateResponse> {
    return this.postJson("score", {
      left: Math.max(0, Math.min(99, Math.trunc(left))),
      right: Math.max(0, Math.min(99, Math.trunc(right))),
      switch_mode: switchMode,
    });
  }

  public startTimer(
    seconds: number,
    options: Omit<TimerPayload, "seconds" | "running"> = {}
  ): Promise<BoardStateResponse> {
    const sec = Math.max(0, Math.min(5999, Math.trunc(seconds)));
    return this.postJson("timer", {
      seconds: sec,
      duration_sec: options.duration_sec ?? sec,
      running: true,
      direction: options.direction ?? "down",
      on_finish: options.on_finish ?? "hold",
      switch_mode: options.switch_mode ?? true,
    });
  }

  public pauseTimer(): Promise<BoardStateResponse> {
    return this.postJson("timer", { running: false });
  }

  public resumeTimer(
    seconds?: number,
    switchMode = true
  ): Promise<BoardStateResponse> {
    const payload: TimerPayload = { running: true, switch_mode: switchMode };
    if (typeof seconds === "number") {
      payload.seconds = Math.max(0, Math.min(5999, Math.trunc(seconds)));
    }
    return this.postJson("timer", payload);
  }

  public updateSettings(settings: SettingsPayload): Promise<BoardStateResponse> {
    return this.postJson("settings", settings);
  }

  public connectStream(
    onState: (state: BoardStateResponse) => void,
    onStatus?: (status: "connected" | "disconnected" | "error") => void
  ): () => void {
    if (typeof WebSocket === "undefined") return () => {};

    let closedByUser = false;
    let reconnectTimer: number | undefined;

    const connect = () => {
      if (closedByUser) return;
      const ws = new WebSocket(this.wsUrl());
      this.socket = ws;

      ws.onopen = () => onStatus?.("connected");
      ws.onmessage = (event) => {
        try {
          const data = JSON.parse(String(event.data)) as BoardStateResponse;
          if (typeof data.seq === "number") {
            if (this.lastSeq !== 0 && data.seq < this.lastSeq) return;
            this.lastSeq = data.seq;
          }
          onState(data);
        } catch {
          onStatus?.("error");
        }
      };
      ws.onerror = () => onStatus?.("error");
      ws.onclose = () => {
        onStatus?.("disconnected");
        if (!closedByUser) {
          reconnectTimer = window.setTimeout(connect, 2000);
        }
      };
    };

    connect();

    return () => {
      closedByUser = true;
      if (reconnectTimer !== undefined) {
        window.clearTimeout(reconnectTimer);
      }
      this.socket?.close();
      this.socket = null;
    };
  }
}
