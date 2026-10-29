import { spawn } from "node:child_process";
const command = process.argv[2];
if (!["dev", "build", "start", "typegen"].includes(command))
  throw new Error("Unsupported command");
const extra = process.argv.slice(3);
if (extra.some((value) => value === "-H" || value.startsWith("--hostname"))) {
  throw new Error(
    "This private workspace supports loopback access only. Host overrides require a separately authenticated deployment.",
  );
}
const args = [
  command,
  ...extra,
  ...(["dev", "start"].includes(command) ? ["--hostname", "127.0.0.1"] : []),
];
const child = spawn(
  process.execPath,
  ["node_modules/next/dist/bin/next", ...args],
  {
    stdio: "inherit",
    env: { ...process.env, NEXT_TELEMETRY_DISABLED: "1" },
  },
);
for (const signal of ["SIGINT", "SIGTERM"])
  process.on(signal, () => child.kill(signal));
child.on("exit", (code) => process.exit(code ?? 1));
