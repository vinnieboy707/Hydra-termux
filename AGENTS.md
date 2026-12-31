# Agent rules — Hydra-termux

PURPOSE: State the working rules for everyone who changes this repository.

Every file in this repository must know its purpose. These rules apply to every change.

1. Every source file has a PURPOSE line at the top of the file. The gate fails when one is missing.
2. Every file listed active in `docs/FILE_PURPOSES.md` is referenced somewhere in the repository.
3. No TypeScript or JavaScript `any` type or cast that silences a diagnostic.
4. No `@ts-ignore` or `@ts-nocheck` comment.
5. Every `tsconfig` enables `compilerOptions.strict`.
6. No empty `catch` or `except` block without a `strict: <reason>` record.
7. No secret in a tracked file: private key, token, API key or password. Never print a secret value.
8. `DRY_RUN` never defaults to false in an example or config file.
9. Generated block markers are balanced in Markdown and HTML.
10. `policy.json` keeps `minProfitOverGasUsd` at 0 when the field exists.
11. `docs/FILE_PURPOSES.md` is generated. After adding, moving or removing a file run `python3 scripts/file_purposes.py --write`.

## Checks

- `python3 scripts/file_purposes.py --check`
- `python3 scripts/agents_rules.py --check`
- Tests: npm test (runs test/purposes.test.cjs with the other tests)
