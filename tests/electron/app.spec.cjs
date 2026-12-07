const { test, expect, _electron: electron } = require("@playwright/test");
const fs = require("node:fs"),
  os = require("node:os"),
  path = require("node:path"),
  readline = require("node:readline");
const { spawn, execFileSync } = require("node:child_process");
const root = path.resolve(__dirname, "../..");
let app, page, temp, server, apiBase, output, errors;
function url(id = 101) {
  return `https://events.webinar.ru/record-new/${id}/test-token-secret`;
}
test.beforeEach(async () => {
  temp = fs.mkdtempSync(path.join(os.tmpdir(), "mtslink-e2e-"));
  output = path.join(temp, "output");
  fs.mkdirSync(output);
  server = spawn(
    path.join(root, ".build-env/Scripts/python.exe"),
    [
      "-u",
      path.join(root, "tests/record_fixture.py"),
      path.join(temp, "media"),
    ],
    { windowsHide: true, stdio: ["pipe", "pipe", "pipe"] },
  );
  const ready = await new Promise((resolve, reject) => {
    const timer = setTimeout(
      () => reject(new Error("Local record fixture failed")),
      15000,
    );
    server.stderr.on("data", (data) => reject(new Error(data.toString())));
    readline.createInterface({ input: server.stdout }).on("line", (line) => {
      const value = JSON.parse(line);
      if (value.port) {
        clearTimeout(timer);
        resolve(value);
      }
    });
  });
  apiBase = `http://127.0.0.1:${ready.port}`;
  const profile = path.join(temp, "profile");
  fs.mkdirSync(profile);
  fs.writeFileSync(
    path.join(profile, "preferences.json"),
    JSON.stringify({ output, theme: "light" }),
  );
  app = await electron.launch({
    executablePath: process.env.MTSLINK_EXECUTABLE || require("electron"),
    args: [
      ...(process.env.MTSLINK_EXECUTABLE ? [] : [root]),
      `--profile-dir=${profile}`,
    ],
    env: {
      ...process.env,
      MTS_LINK_TEST_API: apiBase,
      NO_PROXY: "127.0.0.1,localhost",
    },
  });
  page = await app.firstWindow();
  errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await expect(
    page.getByRole("heading", { name: "Сохраните важные встречи" }),
  ).toBeVisible();
  await expect
    .poll(() =>
      page.evaluate(async () => !!(await window.mtslink.bootstrap()).health),
    )
    .toBe(true);
});
test.afterEach(async () => {
  if (app) await app.close();
  expect(errors).toEqual([]);
  if (server) {
    const closed = new Promise((resolve) => server.once("exit", resolve));
    server.stdin.end();
    await closed;
  }
  const target = path.resolve(temp);
  if (
    !target.startsWith(path.resolve(os.tmpdir()) + path.sep) ||
    !path.basename(target).startsWith("mtslink-e2e-")
  )
    throw new Error("Unsafe temporary path");
  fs.rmSync(target, { recursive: true, force: true });
});
const snapshot = () => page.evaluate(() => window.mtslink.snapshot());
async function add(ids = [101]) {
  await page
    .getByLabel("Ссылки на записи", { exact: true })
    .fill(ids.map((id) => url(id)).join("\n"));
  await page.getByRole("button", { name: "В очередь", exact: true }).click();
  await expect
    .poll(async () => (await snapshot()).jobs.length)
    .toBe(ids.length);
}
async function start() {
  await page.getByRole("button", { name: "Скачать всё", exact: true }).click();
  await expect
    .poll(async () => (await snapshot()).queue_status, { timeout: 45000 })
    .toBe("completed");
  return snapshot();
}
function probe(file) {
  return JSON.parse(
    execFileSync(
      "ffprobe",
      ["-v", "error", "-show_streams", "-show_format", "-of", "json", file],
      { encoding: "utf8", windowsHide: true },
    ),
  );
}

test("real API-style record with multiple video and audio tracks", async () => {
  await add();
  expect(fs.readdirSync(output)).toEqual([]);
  const state = await start();
  expect(state.jobs[0].status).toBe("success");
  const report = probe(state.jobs[0].outputs[0]);
  expect(Number(report.format.duration)).toBeCloseTo(4, 1);
  expect(report.streams.map((item) => item.codec_type).sort()).toEqual([
    "audio",
    "video",
  ]);
  expect(state.jobs[0].video_tracks).toBe(2);
  expect(state.jobs[0].audio_tracks).toBe(2);
  await expect(page.locator(".selected-title")).not.toContainText(
    "test-token-secret",
  );
  await page
    .getByRole("navigation")
    .getByRole("button", { name: "Готовые записи", exact: true })
    .click();
  await expect(page.locator(".record-result")).toHaveCount(1);
  await app.evaluate(({ shell }) => {
    shell.showItemInFolder = () => {};
    shell.openPath = async () => "";
  });
  await page.getByLabel(/Показать результат/).click();
  await page
    .getByRole("button", { name: "Папка записей", exact: true })
    .click();
});
test("video-only fragments, short audio and multiple audio-only outputs", async () => {
  await add([102, 103, 104]);
  const state = await start();
  expect(state.jobs.map((job) => job.status)).toEqual([
    "success",
    "success",
    "success",
  ]);
  expect(Number(probe(state.jobs[0].outputs[0]).format.duration)).toBeCloseTo(
    4,
    1,
  );
  expect(Number(probe(state.jobs[1].outputs[0]).format.duration)).toBeCloseTo(
    4,
    1,
  );
  expect(state.jobs[2].outputs).toHaveLength(2);
  expect(
    fs.readdirSync(output).some((name) => name.startsWith(".mtslink-")),
  ).toBe(false);
});
test("access failure does not stop queue and logs redact tokens", async () => {
  await add([401, 105]);
  const state = await start();
  expect(state.jobs.map((job) => job.status)).toEqual(["error", "success"]);
  await page
    .getByRole("navigation")
    .getByRole("button", { name: "Журнал", exact: true })
    .click();
  await page.getByLabel("Запись для журнала").selectOption(state.jobs[0].id);
  await expect(page.locator(".log-panel")).not.toContainText(
    "test-token-secret",
  );
  await expect(page.locator(".log-panel")).toContainText("доступ");
});
test("duplicate recording names preserve files and clear only records", async () => {
  await add([105, 105]);
  const state = await start();
  expect(state.jobs.every((job) => job.status === "success")).toBe(true);
  expect(state.jobs[0].outputs[0]).not.toBe(state.jobs[1].outputs[0]);
  const files = fs.readdirSync(output);
  await page
    .getByRole("button", { name: "Убрать завершённые", exact: true })
    .click();
  expect((await snapshot()).jobs).toHaveLength(0);
  expect(fs.readdirSync(output)).toEqual(files);
});
test("cancel actual download and retry without losing ready files", async () => {
  await add([105, 999]);
  await page.getByRole("button", { name: "Скачать всё", exact: true }).click();
  await expect
    .poll(async () => (await snapshot()).jobs[0].status, { timeout: 20000 })
    .toBe("success");
  await expect
    .poll(async () => (await snapshot()).jobs[1].status)
    .toBe("running");
  await page
    .getByRole("button", { name: "Остановить очередь", exact: true })
    .click();
  await expect
    .poll(async () => (await snapshot()).queue_status, { timeout: 15000 })
    .toBe("stopped");
  const stopped = await snapshot();
  expect(stopped.jobs[1].status).toBe("cancelled");
  expect(fs.existsSync(stopped.jobs[0].outputs[0])).toBe(true);
  expect(
    fs.readdirSync(output).some((name) => name.startsWith(".mtslink-")),
  ).toBe(false);
  await page.getByLabel(`Повторить ${stopped.jobs[1].title}`).click();
  await expect
    .poll(async () => (await snapshot()).queue_status, { timeout: 45000 })
    .toBe("completed");
  expect((await snapshot()).jobs[1].status).toBe("success");
});
test("batch validation, clipboard, folder and theme persist", async () => {
  await page
    .getByLabel("Ссылки на записи", { exact: true })
    .fill(url() + "\nhttps://evil.test/record/1");
  await page.getByRole("button", { name: "В очередь", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("не похоже");
  expect((await snapshot()).jobs).toHaveLength(0);
  await app.evaluate(
    ({ clipboard, dialog }, data) => {
      clipboard.readText = () => data.url;
      dialog.showOpenDialog = async () => ({
        canceled: false,
        filePaths: [data.output],
      });
    },
    { url: url(105), output },
  );
  await page.getByRole("button", { name: "Вставить", exact: true }).click();
  await expect(
    page.getByLabel("Ссылки на записи", { exact: true }),
  ).toHaveValue(url(105));
  await page
    .getByRole("button", { name: "Изменить папку", exact: true })
    .click();
  await page.getByLabel("Включить тёмную тему").click();
  const saved = JSON.parse(
    fs.readFileSync(path.join(temp, "profile/preferences.json"), "utf8"),
  );
  expect(saved.theme).toBe("dark");
  expect(saved.output).toBe(output);
});
test("light dark layout, zoom and keyboard", async () => {
  await add([101, 105]);
  for (const [width, height, zoom] of [
    [1240, 850, 1],
    [1024, 720, 1],
    [860, 640, 1],
    [1240, 850, 1.5],
  ]) {
    await app.evaluate(
      ({ BrowserWindow }, size) => {
        const window = BrowserWindow.getAllWindows()[0];
        window.setSize(size[0], size[1]);
        window.webContents.setZoomFactor(size[2]);
      },
      [width, height, zoom],
    );
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true);
    await expect(
      page.getByRole("button", { name: "Скачать всё", exact: true }),
    ).toBeVisible();
    const overlap = await page.evaluate(() => {
      const a = document.querySelector("main").getBoundingClientRect(),
        b = document.querySelector(".options").getBoundingClientRect();
      return (
        Math.max(0, Math.min(a.right, b.right) - Math.max(a.left, b.left)) *
        Math.max(0, Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top))
      );
    });
    expect(overlap).toBe(0);
  }
  await app.evaluate(({ BrowserWindow }) => {
    const window = BrowserWindow.getAllWindows()[0];
    window.setSize(1240, 850);
    window.webContents.setZoomFactor(1);
  });
  await page.keyboard.press("Tab");
  expect(
    await page.evaluate(
      () => getComputedStyle(document.activeElement).outlineStyle,
    ),
  ).toBe("solid");
  await page.evaluate(() => {
    document.activeElement?.blur();
    document.querySelector("main").scrollTop = 0;
  });
  const directory = path.join(root, "docs/screenshots");
  fs.mkdirSync(directory, { recursive: true });
  const style =
    ".destination p{font-size:0}.destination p:after{content:'Локальная папка записей';font-size:10px}";
  await page.screenshot({
    path: path.join(directory, "queue-light.png"),
    animations: "disabled",
    style,
  });
  await page.getByLabel("Включить тёмную тему").click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.screenshot({
    path: path.join(directory, "queue-dark.png"),
    animations: "disabled",
    style,
  });
});
test("close active task can continue or stop and exit releases backend", async () => {
  const boot = await page.evaluate(() => window.mtslink.bootstrap());
  expect(boot.health.bundled).toBe(!!process.env.MTSLINK_EXECUTABLE);
  expect(await page.evaluate(() => typeof window.require)).toBe("undefined");
  await add([999]);
  await page.getByRole("button", { name: "Скачать всё", exact: true }).click();
  const pid = await app.evaluate(
    () =>
      process
        ._getActiveHandles()
        .find((handle) =>
          handle.spawnargs?.some((arg) =>
            /worker\.py|mtslink-backend\.exe/.test(arg),
          ),
        )?.pid,
  );
  expect(pid).toBeGreaterThan(0);
  await app.evaluate(({ dialog, BrowserWindow }) => {
    dialog.showMessageBox = async () => ({ response: 0 });
    BrowserWindow.getAllWindows()[0].close();
  });
  await expect(
    page.getByRole("button", { name: "Остановить очередь", exact: true }),
  ).toBeVisible();
  const closed = app.waitForEvent("close");
  await app.evaluate(({ dialog, BrowserWindow }) => {
    dialog.showMessageBox = async () => ({ response: 1 });
    BrowserWindow.getAllWindows()[0].close();
  });
  await closed;
  app = null;
  await expect
    .poll(() => {
      try {
        process.kill(pid, 0);
        return true;
      } catch {
        return false;
      }
    })
    .toBe(false);
  expect(fs.readdirSync(output)).toEqual([]);
});
