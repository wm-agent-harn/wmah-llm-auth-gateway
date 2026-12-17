import { resolve } from "node:path"
import tailwindcss from "@tailwindcss/vite"
import react from "@vitejs/plugin-react"
import { defineConfig, type Plugin } from "vite"

import { API_PREFIX, AUTH_PREFIX, BASE_PATH } from "./src/lib/constants.ts"

// `npm run dev` only: where the dev server forwards API and sign-in requests — a running
// `wmah-lag-admin`, e.g. http://127.0.0.1:<LAG_ADMIN_PORT>. `changeOrigin` makes the Host
// header that address, which is the only Host the backend answers. Unset, the dev server
// serves the UI alone.
const DEV_BACKEND_ENV = "LAG_ADMIN_DEV_BACKEND"
const devBackend = process.env[DEV_BACKEND_ENV]

const FONT_FILE = /\.woff2?$/
const WOFF_FILE = /\.woff$/
// `, url(<file>) format("woff")`: the fallback Fontsource lists after each woff2 source.
// Read by its format: while the CSS is being built, the url is a placeholder for the file.
const WOFF_SOURCE =
  /,\s*url\(\s*(["']?)[^"')]+\1\s*\)\s*format\(\s*(["'])woff\2\s*\)/g

// Every browser Vite's build target covers reads woff2, so the woff fallbacks would only add
// megabytes to the dist and dead sources to the render-blocking CSS. The sources go in a
// transform that runs after Vite's own CSS one, when Tailwind has inlined the @fontsource
// imports, and before the file is named by its content's hash; the files themselves are in
// the bundle by then.
function woff2Only(): Plugin {
  return {
    name: "woff2-only",
    apply: "build",
    transform: {
      filter: { id: /\.css$/ },
      handler: (css) => ({ code: css.replace(WOFF_SOURCE, ""), map: null }),
    },
    generateBundle(_options, bundle) {
      for (const name of Object.keys(bundle))
        if (WOFF_FILE.test(name)) delete bundle[name]
    },
  }
}

// https://vite.dev/config/
export default defineConfig({
  // The backend serves the build at the root of its origin (LAG_ADMIN_UI_DIST).
  base: `${BASE_PATH}/`,
  plugins: [react(), tailwindcss(), woff2Only()],
  resolve: {
    alias: {
      "@": resolve(import.meta.dirname, "./src"),
    },
  },
  build: {
    // A font is never inlined as a data: URI: the small slices would come with the
    // render-blocking CSS whether a screen uses their unicode-range or not. Other assets keep
    // Vite's default.
    assetsInlineLimit: (file) => (FONT_FILE.test(file) ? false : undefined),
  },
  server: {
    proxy: devBackend
      ? {
          [API_PREFIX]: { target: devBackend, changeOrigin: true },
          [AUTH_PREFIX]: { target: devBackend, changeOrigin: true },
        }
      : undefined,
  },
})
