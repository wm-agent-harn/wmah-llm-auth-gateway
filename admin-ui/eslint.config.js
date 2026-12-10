import js from '@eslint/js'
import globals from 'globals'
import reactHooks from 'eslint-plugin-react-hooks'
import reactRefresh from 'eslint-plugin-react-refresh'
import tseslint from 'typescript-eslint'
import { defineConfig, globalIgnores } from 'eslint/config'

export default defineConfig([
  globalIgnores(['dist']),
  {
    files: ['**/*.{ts,tsx}'],
    extends: [
      js.configs.recommended,
      tseslint.configs.recommended,
      reactHooks.configs.flat.recommended,
      reactRefresh.configs.vite,
    ],
    languageOptions: {
      globals: globals.browser,
    },
    rules: {
      'react-refresh/only-export-components': 'off',
    },
  },
  {
    // Playwright, not React: fixtures are `async ({}, use) => …`, and `use` is not a hook.
    files: [
      'e2e/**/*.ts',
      'e2e-shared/**/*.ts',
      'console-e2e/**/*.ts',
      'playwright.config.ts',
      'playwright.console.config.ts',
    ],
    languageOptions: {
      globals: globals.node,
    },
    rules: {
      'react-hooks/rules-of-hooks': 'off',
      'no-empty-pattern': 'off',
    },
  },
  {
    // The developer console's lane tests the gateway, not the admin app (#83): it and the
    // plumbing both lanes share import nothing from the admin app's sources or its lane.
    files: ['console-e2e/**/*.ts', 'e2e-shared/**/*.ts', 'playwright.console.config.ts'],
    rules: {
      'no-restricted-imports': [
        'error',
        {
          patterns: [
            {
              group: ['**/src/**', '**/e2e/**', '@/**'],
              message:
                'the console lane and e2e-shared/ must not depend on the admin app or its lane',
            },
          ],
        },
      ],
    },
  },
])
