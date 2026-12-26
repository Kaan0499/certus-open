# Pull Request — Certus

## What does this PR change?

<!-- One or two sentences: the problem and the approach. -->

## Why this way?

<!-- Key decision + alternative considered, or link to the ADR. -->

## How was it verified?

- [ ] `make lint` green (ruff + eslint/prettier)
- [ ] `make typecheck` green (mypy strict core/domains + tsc -b)
- [ ] `make test` green locally (pytest; vitest if web touched)
- [ ] New behavior covered by new tests
- [ ] CI fully green on this branch

## Discipline checklist

- [ ] No product-behavior change without a test proving it
- [ ] `spec/contracts/` untouched (frozen)
- [ ] No secrets / real client data / build artifacts committed
- [ ] CHANGELOG.md updated under "Unreleased" (if user-visible)
- [ ] ADR added for any decision a future engineer would question

## Screenshots / evidence

<!-- For UI changes: before/after. For gates: command output. -->
