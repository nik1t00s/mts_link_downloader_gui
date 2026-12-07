module.exports = {
  testDir: "tests/electron",
  timeout: 60000,
  workers: 1,
  reporter: "list",
  use: { trace: "retain-on-failure" },
};
