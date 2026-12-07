import { useCallback, useEffect, useRef, useState } from "react";
import {
  ArrowDownToLine,
  Check,
  ChevronRight,
  Clipboard,
  Download,
  FileVideo,
  FolderOpen,
  Layers3,
  Loader2,
  Mic,
  Moon,
  Plus,
  RotateCcw,
  Settings2,
  ShieldCheck,
  Square,
  Sun,
  Terminal,
  Trash2,
  Video,
  X,
} from "lucide-react";
import type { Bootstrap, Job, Snapshot } from "./types";
const phases: Record<string, string> = {
  queued: "В очереди",
  information: "Получаем запись",
  downloading: "Скачиваем дорожки",
  assembling: "Собираем запись",
  done: "Готово",
  error: "Ошибка",
  cancelled: "Остановлено",
};
const nav = [
  { id: "queue", label: "Загрузки", icon: Layers3 },
  { id: "results", label: "Готовые записи", icon: FileVideo },
  { id: "logs", label: "Журнал", icon: Terminal },
  { id: "tools", label: "Приложение", icon: Settings2 },
];
function size(value: number) {
  if (!value) return "—";
  const units = ["Б", "КБ", "МБ", "ГБ"];
  let i = 0;
  while (value >= 1024 && i < 3) {
    value /= 1024;
    i++;
  }
  return `${value.toLocaleString("ru-RU", { maximumFractionDigits: 1 })} ${units[i]}`;
}
export function App() {
  const api = window.mtslink;
  const [data, setData] = useState<Bootstrap | null>(null),
    [state, setState] = useState<Snapshot | null>(null),
    [loading, setLoading] = useState(true),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const [view, setView] = useState("queue"),
    [urls, setUrls] = useState(""),
    [filter, setFilter] = useState("all"),
    [selectedId, setSelectedId] = useState("");
  const lock = useRef(false);
  const accept = useCallback(
    (next: Snapshot) =>
      setState((old) => (old && old.revision > next.revision ? old : next)),
    [],
  );
  const apply = useCallback(
    (next: Bootstrap) => {
      setData(next);
      accept(next.snapshot);
      document.documentElement.dataset.theme = next.preferences.theme;
    },
    [accept],
  );
  const boot = useCallback(async () => {
    if (!api) {
      setError("Откройте MTSLink.exe для загрузки записей.");
      setLoading(false);
      return;
    }
    try {
      apply(await api.bootstrap());
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, [api, apply]);
  useEffect(() => {
    void boot();
    if (!api) return;
    const off = api.onState(accept),
      offError = api.onError((message) => {
        setError(message);
        setState((old) =>
          old
            ? {
                ...old,
                queue_status: "stopped",
                jobs: old.jobs.map((job) =>
                  job.status === "running"
                    ? {
                        ...job,
                        status: "error",
                        phase: "error",
                        error: message,
                      }
                    : job,
                ),
              }
            : old,
        );
      });
    return () => {
      off();
      offError();
    };
  }, [api, boot, accept]);
  async function action(task: () => Promise<void>) {
    if (lock.current) return;
    lock.current = true;
    setBusy(true);
    setError("");
    try {
      await task();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      lock.current = false;
      setBusy(false);
    }
  }
  const jobs = state?.jobs || [],
    active =
      state?.queue_status === "running" || state?.queue_status === "stopping",
    ready = jobs.filter((job) => job.status === "success"),
    queued = jobs.filter((job) => job.status === "queued"),
    errors = jobs.filter((job) => job.status === "error");
  const selected =
    jobs.find((job) => job.id === selectedId) ||
    jobs.find((job) => job.status === "running") ||
    jobs.at(-1);
  const shown = jobs.filter(
    (job) =>
      filter === "all" ||
      (filter === "waiting" && ["queued", "running"].includes(job.status)) ||
      (filter === "ready" && job.status === "success") ||
      (filter === "error" && ["error", "cancelled"].includes(job.status)),
  );
  function add() {
    void action(async () => {
      const next = await api!.add(
        urls
          .split(/\r?\n/)
          .map((value) => value.trim())
          .filter(Boolean),
      );
      accept(next);
      setSelectedId(next.jobs.at(-1)?.id || "");
      setUrls("");
    });
  }
  function theme() {
    void action(async () =>
      apply(
        await api!.preferences({
          theme: data?.preferences.theme === "dark" ? "light" : "dark",
        }),
      ),
    );
  }
  function retry(job: Job) {
    void action(async () => {
      accept(await api!.retry(job.id));
      if (!active) accept(await api!.start());
    });
  }
  function jobRow(job: Job) {
    return (
      <article
        className={`queue-item ${selected?.id === job.id ? "focused" : ""}`}
        key={job.id}
      >
        <span className="job-icon">
          <FileVideo size={22} />
        </span>
        <div className="job-copy">
          <div>
            <button className="job-title" onClick={() => setSelectedId(job.id)}>
              {job.title}
            </button>
            <span className={`job-status ${job.status}`}>
              {phases[job.phase] || job.phase}
            </span>
          </div>
          <p>{job.display_url}</p>
          {job.status === "running" && (
            <>
              <progress
                aria-label={`Прогресс ${job.title}`}
                max={100}
                value={job.progress}
              />
              <small>
                {job.phase === "assembling"
                  ? "Сборка итогового файла"
                  : `${job.progress.toFixed(0)}%`}{" "}
                · {job.details}
              </small>
            </>
          )}
          {job.status === "success" && (
            <small className="result-name">
              {job.outputs.length} файлов · {size(job.size)}
            </small>
          )}
          {job.error && <p className="job-error">{job.error}</p>}
        </div>
        <div className="job-actions">
          {job.status === "success" ? (
            <button
              className="icon-button"
              aria-label={`Показать файл ${job.title}`}
              onClick={() =>
                void action(async () => {
                  await api!.reveal(job.id);
                })
              }
            >
              <FolderOpen size={17} />
            </button>
          ) : ["error", "cancelled"].includes(job.status) ? (
            <button
              className="icon-button"
              aria-label={`Повторить ${job.title}`}
              onClick={() => retry(job)}
              disabled={busy || state?.queue_status === "stopping"}
            >
              <RotateCcw size={17} />
            </button>
          ) : null}
          <button
            className="icon-button"
            aria-label={`Убрать ${job.title}`}
            onClick={() =>
              void action(async () => accept(await api!.remove(job.id)))
            }
            disabled={busy || job.status === "running"}
          >
            <X size={16} />
          </button>
        </div>
      </article>
    );
  }
  return (
    <div className="app">
      <aside className="navigation">
        <div className="brand">
          <span>
            <Video size={23} />
          </span>
          <div>
            MTS Link<small>Ваши записи под рукой</small>
          </div>
        </div>
        <nav aria-label="Навигация">
          {nav.map(({ id, label, icon: Icon }) => (
            <button
              key={id}
              className={view === id ? "selected" : ""}
              onClick={() => setView(id)}
            >
              <Icon size={18} />
              <span>{label}</span>
              {id === "queue" && jobs.length > 0 && <b>{jobs.length}</b>}
            </button>
          ))}
        </nav>
        <div className="local-note">
          <ShieldCheck size={19} />
          <strong>Доступ остаётся вашим</strong>
          <p>Токены скрыты в журнале. Записи сохраняются на компьютере.</p>
        </div>
        <button
          className="theme"
          onClick={theme}
          disabled={busy || !data}
          aria-label={
            data?.preferences.theme === "dark"
              ? "Включить светлую тему"
              : "Включить тёмную тему"
          }
        >
          {data?.preferences.theme === "dark" ? (
            <Sun size={17} />
          ) : (
            <Moon size={17} />
          )}
          <span>
            {data?.preferences.theme === "dark"
              ? "Светлая тема"
              : "Тёмная тема"}
          </span>
        </button>
      </aside>
      <div className="workspace">
        <header>
          <span>
            MTS Link
            <ChevronRight size={13} />
            <b>{nav.find((item) => item.id === view)?.label}</b>
          </span>
          <span className="header-note">
            <i />
            {active ? "Очередь выполняется" : "Готов к работе"}
          </span>
        </header>
        {error && (
          <div className="alert" role="alert">
            <span>{error}</span>
            <button aria-label="Закрыть сообщение" onClick={() => setError("")}>
              <X size={16} />
            </button>
          </div>
        )}
        {loading ? (
          <div className="loading">
            <Loader2 className="spin" />
            Запускаем загрузчик…
          </div>
        ) : (
          <div className={`content ${view === "queue" ? "with-options" : ""}`}>
            <main>
              <div className="heading">
                <p className="eyebrow">
                  {view === "queue"
                    ? "ВСТРЕЧИ И ВЕБИНАРЫ"
                    : view === "results"
                      ? "УЖЕ НА КОМПЬЮТЕРЕ"
                      : view === "logs"
                        ? "ПРОЦЕСС ЗАГРУЗКИ"
                        : "НА ЭТОМ КОМПЬЮТЕРЕ"}
                </p>
                <h1>
                  {view === "queue"
                    ? "Сохраните важные встречи"
                    : view === "results"
                      ? "Готовые записи"
                      : view === "logs"
                        ? "Журнал задач"
                        : "Приложение"}
                </h1>
                <p>
                  {view === "queue"
                    ? "Добавьте ссылки. Дорожки записи соберём в готовый файл."
                    : view === "results"
                      ? "Результаты текущей очереди. Файлы остаются после выхода."
                      : view === "logs"
                        ? "Этапы обработки и понятные ошибки без токенов доступа."
                        : "Инструменты для скачивания и сборки записей."}
                </p>
              </div>
              {state?.warning && (
                <div className="warning" role="alert">
                  {state.warning}
                </div>
              )}
              {view === "queue" ? (
                <>
                  <section className="link-card">
                    <form
                      onSubmit={(e) => {
                        e.preventDefault();
                        add();
                      }}
                    >
                      <label htmlFor="record-links">Ссылки на записи</label>
                      <textarea
                        id="record-links"
                        value={urls}
                        onChange={(e) => setUrls(e.target.value)}
                        placeholder="https://…/record-new/…"
                        rows={2}
                        spellCheck={false}
                        disabled={busy}
                      />
                      <div className="input-actions">
                        <span>Несколько ссылок — по одной на строку</span>
                        <button
                          type="button"
                          className="subtle"
                          onClick={() =>
                            void action(async () =>
                              setUrls(await api!.clipboard()),
                            )
                          }
                          disabled={busy}
                        >
                          <Clipboard size={15} />
                          Вставить
                        </button>
                        <button
                          type="submit"
                          className="primary"
                          disabled={!urls.trim() || busy || !data}
                        >
                          <Plus size={16} />В очередь
                        </button>
                      </div>
                    </form>
                  </section>
                  <div className="queue-toolbar">
                    <div
                      className="filters"
                      role="group"
                      aria-label="Статус задач"
                    >
                      {[
                        ["all", "Все"],
                        ["waiting", "В работе"],
                        ["ready", "Готовые"],
                        ["error", "Ошибки"],
                      ].map(([id, label]) => (
                        <button
                          key={id}
                          aria-pressed={filter === id}
                          onClick={() => setFilter(id)}
                        >
                          {label}
                        </button>
                      ))}
                    </div>
                    <button
                      className="subtle"
                      disabled={
                        busy ||
                        !jobs.some((job) =>
                          ["success", "error", "cancelled"].includes(
                            job.status,
                          ),
                        )
                      }
                      onClick={() =>
                        void action(async () => accept(await api!.clear()))
                      }
                    >
                      <Trash2 size={14} />
                      Убрать завершённые
                    </button>
                  </div>
                  {shown.length ? (
                    <div>{shown.map(jobRow)}</div>
                  ) : (
                    <div className="empty-record">
                      <span>
                        <Video size={40} strokeWidth={1.3} />
                      </span>
                      <h2>
                        {jobs.length
                          ? "Таких задач пока нет"
                          : "Записи начнут появляться здесь"}
                      </h2>
                      <p>
                        Вставьте ссылку МТС Линк и добавьте её в очередь.
                        <br />
                        Скачивание начнётся, когда вы нажмёте «Скачать всё».
                      </p>
                    </div>
                  )}
                  <div className="queue-bottom">
                    <p>
                      {ready.length} готово · {queued.length} ожидает ·{" "}
                      {errors.length} с ошибкой
                    </p>
                    {active ? (
                      <button
                        className="stop"
                        disabled={busy || state?.queue_status === "stopping"}
                        onClick={() =>
                          void action(async () => accept(await api!.cancel()))
                        }
                      >
                        <Square size={13} />
                        Остановить очередь
                      </button>
                    ) : (
                      <button
                        className="primary"
                        disabled={busy || !queued.length}
                        onClick={() =>
                          void action(async () => accept(await api!.start()))
                        }
                      >
                        <Download size={16} />
                        Скачать всё
                      </button>
                    )}
                  </div>
                </>
              ) : view === "results" ? (
                <>
                  {ready.length ? (
                    <>
                      <div className="queue-metrics">
                        <article>
                          <small>Записей</small>
                          <strong>{ready.length}</strong>
                        </article>
                        <article>
                          <small>Файлов</small>
                          <strong>
                            {ready.reduce(
                              (sum, job) => sum + job.outputs.length,
                              0,
                            )}
                          </strong>
                        </article>
                        <article>
                          <small>Сохранено</small>
                          <strong>
                            {size(
                              ready.reduce((sum, job) => sum + job.size, 0),
                            )}
                          </strong>
                        </article>
                      </div>
                      {ready.map((job) => (
                        <section className="record-result" key={job.id}>
                          <h2>{job.title}</h2>
                          {job.outputs.map((file, index) => (
                            <div key={file}>
                              <FileVideo size={19} />
                              <span title={file}>
                                {file.split(/[\\/]/).pop()}
                              </span>
                              <button
                                aria-label={`Показать результат ${job.title} ${index + 1}`}
                                onClick={() =>
                                  void action(async () => {
                                    await api!.reveal(job.id, index);
                                  })
                                }
                              >
                                <FolderOpen size={16} />
                              </button>
                            </div>
                          ))}
                        </section>
                      ))}
                    </>
                  ) : (
                    <div className="empty">
                      <FolderOpen size={37} />
                      <h2>Результаты появятся здесь</h2>
                      <p>Добавьте запись и запустите загрузку.</p>
                    </div>
                  )}
                </>
              ) : view === "logs" ? (
                <>
                  {jobs.length ? (
                    <>
                      <label className="log-select">
                        Запись
                        <select
                          aria-label="Запись для журнала"
                          value={selected?.id || ""}
                          onChange={(e) => setSelectedId(e.target.value)}
                        >
                          {jobs.map((job) => (
                            <option value={job.id} key={job.id}>
                              {job.title}
                            </option>
                          ))}
                        </select>
                      </label>
                      <div className="log-panel">
                        <div>
                          <span className={`job-status ${selected?.status}`}>
                            {phases[selected?.phase || "queued"]}
                          </span>
                          <span>Последние 150 сообщений</span>
                        </div>
                        <pre tabIndex={0}>
                          {selected?.logs.join("\n") ||
                            "Сообщений пока нет. Запустите загрузку, чтобы увидеть этапы."}
                        </pre>
                      </div>
                    </>
                  ) : (
                    <div className="empty">
                      <Terminal size={37} />
                      <h2>Пока без сообщений</h2>
                      <p>Журнал появится после запуска очереди.</p>
                    </div>
                  )}
                </>
              ) : (
                <>
                  <section className="info-card">
                    <ShieldCheck size={26} />
                    <div>
                      <h2>Записи сохраняются локально</h2>
                      <p>
                        Приложение использует доступ из ссылки записи. Cookies
                        браузера автоматически не читаются.
                      </p>
                    </div>
                  </section>
                  <section className="tool-list">
                    <h2>Готовность инструментов</h2>
                    {[
                      [
                        "Загрузчик",
                        data?.health.yt_dlp || "Недоступен",
                        !!data,
                      ],
                      [
                        "FFmpeg",
                        data?.health.ffmpeg ? "Доступен" : "Не найден в PATH",
                        !!data?.health.ffmpeg,
                      ],
                      [
                        "FFprobe",
                        data?.health.ffprobe ? "Доступен" : "Не найден в PATH",
                        !!data?.health.ffprobe,
                      ],
                    ].map(([name, detail, ok]) => (
                      <div key={String(name)}>
                        <span>{name}</span>
                        <strong className={ok ? "available" : "unavailable"}>
                          {detail}
                        </strong>
                      </div>
                    ))}
                  </section>
                  <p className="tools-help">
                    FFmpeg и FFprobe нужны для сборки нескольких дорожек.
                    Готовый одиночный файл можно скачать без сборки. После
                    установки инструментов перезапустите приложение. Python
                    отдельно не требуется.
                  </p>
                  <button
                    onClick={() =>
                      void action(async () => {
                        await boot();
                      })
                    }
                    disabled={busy}
                  >
                    <RotateCcw size={16} />
                    Проверить инструменты
                  </button>
                </>
              )}
            </main>
            {view === "queue" && (
              <aside className="options">
                <div className="panel-title">
                  <span>Сохранение записи</span>
                  <Settings2 size={17} />
                </div>
                <h3>Куда сохранить</h3>
                <section className="destination">
                  <FolderOpen size={18} />
                  <p title={data?.preferences.output}>
                    {data?.preferences.output}
                  </p>
                  <button
                    disabled={busy}
                    onClick={() =>
                      void action(async () => {
                        const output = await api!.pickOutput();
                        if (output)
                          setData((old) =>
                            old
                              ? {
                                  ...old,
                                  preferences: { ...old.preferences, output },
                                }
                              : old,
                          );
                      })
                    }
                  >
                    Изменить папку
                  </button>
                </section>
                <p className="hint">
                  Новая папка применяется к следующим добавленным записям.
                </p>
                <h3>{selected ? "Выбранная запись" : "Этапы загрузки"}</h3>
                {selected && (
                  <div className="selected-title">
                    <strong>{selected.title}</strong>
                    <p>{selected.display_url}</p>
                  </div>
                )}
                <ol className="steps">
                  {[
                    ["information", "Получить запись"],
                    ["downloading", "Скачать дорожки"],
                    ["assembling", "Собрать файл"],
                    ["done", "Сохранить результат"],
                  ].map(([id, label], index) => {
                    const current = selected?.phase === id;
                    const done =
                      selected?.status === "success" ||
                      [
                        "information",
                        "downloading",
                        "assembling",
                        "done",
                      ].indexOf(selected?.phase || "") > index;
                    return (
                      <li
                        key={id}
                        className={current ? "current" : done ? "done" : ""}
                      >
                        <span>{done ? <Check size={13} /> : index + 1}</span>
                        {label}
                      </li>
                    );
                  })}
                </ol>
                {selected?.sources_count != null && (
                  <div className="track-count">
                    <div>
                      <Video size={16} />
                      <span>Видео</span>
                      <b>{selected.video_tracks}</b>
                    </div>
                    <div>
                      <Mic size={16} />
                      <span>Аудио</span>
                      <b>{selected.audio_tracks}</b>
                    </div>
                    <p>Найдено источников: {selected.sources_count}</p>
                  </div>
                )}
                <div className="options-note">
                  <ShieldCheck size={16} />
                  <p>
                    Существующие файлы не перезаписываются. После отмены
                    временные дорожки удаляются.
                  </p>
                </div>
              </aside>
            )}
          </div>
        )}
        <footer>
          <span>
            <i />
            {state?.queue_status === "stopping"
              ? "Останавливаем загрузку"
              : active
                ? "Загрузка выполняется"
                : ready.length
                  ? "Записи сохранены"
                  : "Готов к работе"}
          </span>
          <button
            disabled={!data || busy}
            onClick={() =>
              void action(async () => {
                await api!.openOutput();
              })
            }
          >
            <FolderOpen size={13} />
            Папка записей
          </button>
        </footer>
      </div>
    </div>
  );
}
