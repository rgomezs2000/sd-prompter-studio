import { defineConfig } from "@playwright/test";
import { withGuidepup } from "@guidepup/playwright";

// Windows uses NVDA + Chromium; macOS uses VoiceOver + WebKit (Safari engine);
// Linux uses Orca + Firefox.  Only the Windows/NVDA path has been validated in
// this repository; the others are the documented Guidepup defaults.
const browserName = process.platform === "darwin" ? "webkit" : process.platform === "linux" ? "firefox" : "chromium";

export default withGuidepup(defineConfig({
  testDir: "./tests",
  testMatch: "screen-reader.spec.mjs",
  timeout: 300000,
  retries: 0,
  reporter: [["list"]],
  use: {
    browserName,
    viewport: { width: 1280, height: 800 },
  },
}));
