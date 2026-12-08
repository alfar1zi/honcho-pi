// Version discovery against the GitHub repository.
//
// honcho-pi has no npm releases and no releases list; the source of truth is
// the default branch. We pin installs to an exact commit so that a later
// "update" has a deterministic "from" version to compare and upgrade.

import { execFileSync } from "node:child_process";

const REPO = "alfar1zi/honcho-pi";
const SHA_RE = /^[0-9a-f]{40}$/i;

export function isValidSha(sha) {
  return typeof sha === "string" && SHA_RE.test(sha);
}

// Latest commit hash of origin/main, or null when offline.
export function latestSha() {
  try {
    const sha = execFileSync("git", ["ls-remote", `https://github.com/${REPO}.git`, "HEAD"], {
      encoding: "utf8",
      timeout: 15_000,
    })
      .split(/\s+/)[0]
      .trim();
    return isValidSha(sha) ? sha : null;
  } catch {
    return null;
  }
}

export function repoUrl() {
  return `https://github.com/${REPO}`;
}
