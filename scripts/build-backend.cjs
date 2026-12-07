const { spawnSync } = require("node:child_process");
const path = require("node:path");
const fs = require("node:fs");
const root = path.resolve(__dirname, "..");
const python =
  process.env.MTSLINK_PYTHON ||
  path.join(root, ".build-env", "Scripts", "python.exe");
if (!fs.existsSync(python))
  throw new Error("Подготовьте .build-env по README перед сборкой backend.");
const result = spawnSync(
  python,
  [
    "-m",
    "PyInstaller",
    "--noconfirm",
    "--clean",
    "--onedir",
    "--name",
    "mtslink-backend",
    "--distpath",
    "build/backend",
    "--workpath",
    "build/pyinstaller",
    "--specpath",
    "build",
    "--paths",
    ".",
    "--collect-all",
    "yt_dlp",
    "--collect-all",
    "yt_dlp_ejs",
    "--copy-metadata",
    "yt-dlp",
    "--copy-metadata",
    "requests",
    "--copy-metadata",
    "urllib3",
    "--copy-metadata",
    "certifi",
    "backend/worker.py",
  ],
  { cwd: root, stdio: "inherit", windowsHide: true },
);
if (result.error) throw result.error;
process.exitCode = result.status || 0;
