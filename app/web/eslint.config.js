// ESLint flat config (v9) — Certus review UI.
// Philosophy mirrors the Python side: correctness first, style left to
// prettier. react-hooks rules are error-level: hook misuse is a real bug.
import js from "@eslint/js";
import reactHooks from "eslint-plugin-react-hooks";
import refresh from "eslint-plugin-react-refresh";
import tseslint from "typescript-eslint";

export default tseslint.config(
  { ignores: ["dist", "coverage", "node_modules", "e2e/.visual_*", "src/integration/generated.ts"] },
  {
    files: ["src/**/*.{ts,tsx}"],
    extends: [js.configs.recommended, ...tseslint.configs.recommended],
    plugins: {
      "react-hooks": reactHooks,
      "react-refresh": refresh,
    },
    rules: {
      ...reactHooks.configs.recommended.rules,
      // The app's established data-fetch idiom seeds state from effects on
      // mount. Migrating to route loaders changes observable render timing —
      // tracked as follow-up work, not an autofix.
      "react-hooks/set-state-in-effect": "warn",
      "react-refresh/only-export-components": ["warn", { allowConstantExport: true }],
      "@typescript-eslint/no-unused-vars": [
        "error",
        { argsIgnorePattern: "^_", varsIgnorePattern: "^_" },
      ],
      "@typescript-eslint/no-explicit-any": "warn",
    },
  },
);
