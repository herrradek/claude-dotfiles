# Testing Requirements

## Minimum Test Coverage: the project's CI floor, else 80%

When the project's CI enforces a coverage floor, that floor is the bar, in both directions:
never stop at 80% when CI requires more, and never treat 80% as a gate CI does not have.
Read the floor from CI itself (e.g. `--cov-fail-under`/`coverage report --fail-under`,
`test.coverage.thresholds` in `vite.config.ts`), per metric where CI sets several. Example, RCP
on 2026-11-30: backend 92, frontend 74 statements / 74 branches / 62 functions / 78 lines.
A floor is a ratchet: raise it as coverage grows, never lower it to turn a build green.
80% applies only where the project's CI sets no floor.

Test Types (ALL required):
1. **Unit Tests** - Individual functions, utilities, components
2. **Integration Tests** - API endpoints, database operations
3. **E2E Tests** - Critical user flows (framework chosen per language)

## Test-Driven Development

MANDATORY workflow:
1. Write test first (RED)
2. Run test - it should FAIL
3. Write minimal implementation (GREEN)
4. Run test - it should PASS
5. Refactor (IMPROVE)
6. Verify coverage meets the project's CI floor (80% where CI sets none)

## Troubleshooting Test Failures

1. Use **tdd-guide** agent
2. Check test isolation
3. Verify mocks are correct
4. Fix implementation, not tests (unless tests are wrong)

## Agent Support

- **tdd-guide** - Use PROACTIVELY for new features, enforces write-tests-first

## Test Structure (AAA Pattern)

Prefer Arrange-Act-Assert structure for tests:

```typescript
test('calculates similarity correctly', () => {
  // Arrange
  const vector1 = [1, 0, 0]
  const vector2 = [0, 1, 0]

  // Act
  const similarity = calculateCosineSimilarity(vector1, vector2)

  // Assert
  expect(similarity).toBe(0)
})
```

### Test Naming

Use descriptive names that explain the behavior under test:

```typescript
test('returns empty array when no markets match query', () => {})
test('throws error when API key is missing', () => {})
test('falls back to substring search when Redis is unavailable', () => {})
```
