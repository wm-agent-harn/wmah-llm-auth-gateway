// What the console lane reads from the package its gateway runs.

import { execFileSync } from "node:child_process"

import { REPO_ROOT, uvCacheDir } from "../e2e-shared/lane.ts"
import { EXPIRING_SOON_CONSTANT, EXPIRING_SOON_MODULE } from "./lane.ts"

/** The gateway's expiring-soon threshold, from the same package and interpreter the lane's
 * gateway runs (a PYTHONPATH the run sets reaches both). */
export function expiringSoonDays(): number {
  const printed = execFileSync(
    "uv",
    [
      "run",
      "python",
      "-c",
      `from ${EXPIRING_SOON_MODULE} import ${EXPIRING_SOON_CONSTANT}; print(${EXPIRING_SOON_CONSTANT})`,
    ],
    {
      cwd: REPO_ROOT,
      encoding: "utf-8",
      env: { ...process.env, UV_CACHE_DIR: uvCacheDir() },
    }
  ).trim()
  const days = Number(printed)
  if (!Number.isInteger(days) || days < 1)
    throw new Error(
      `${EXPIRING_SOON_MODULE}.${EXPIRING_SOON_CONSTANT} is not a day count: ${printed}`
    )
  return days
}
