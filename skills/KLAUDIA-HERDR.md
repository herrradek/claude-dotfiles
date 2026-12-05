# Claude Code skills: Klaudia and herdr

Two personal Claude Code skills and four advisor agents, published without any
employer or client context. Mechanisms are kept; project facts are replaced by
examples (`acme/widget` on `gitlab.example.com`, people `alice`, `bob`).

| Path | What it is |
|---|---|
| `skills/klaudia/` | Klaudia, a burnt-out Big Four project manager persona: status, delta, go/no-go, review queue and tracker writes from real git and GitLab data, never invented numbers. Collector `collect.py`, writer `track.py`, rules-registry linter, SHA-pinned merge script, review-eval harness, tests. Polish persona, answers PL/EN. See its README. |
| `skills/herdr/` | `/herdr`: the Claude Code session only coordinates; a crew of agents on a cheap OpenAI-compatible model does the work in herdr panes, with Codex as the second-family blind reviewer. `crew.sh` helper with an owner settings file, OpenCode permission config (allowlist, read-only reviewer profile, env scrub), automated permission probe, templates. See its README. |
| `agents/klaudiusz.md` | advisor: architecture, technical debt, release and operations |
| `agents/klaus.md` | advisor: tests, coverage types, mutation testing, spec vs implementation |
| `agents/krystian.md` | advisor: security, trust boundaries, access control, supply chain |
| `agents/kinga.md` | advisor: domain and regulatory compliance, traceability of business rules |
| `agents/PROTOCOL.md` | shared rules every advisor reads first (read-only, evidence, short verdict, LEARNING block) |
| `agents/hooks/advisor-readonly.py` | `PreToolUse` hook the advisors declare: blocks writing shell commands (git/glab writes, curl writes, rm outside /tmp, `track.py --apply`) |

The advisors are read-only reviewers that Klaudia convenes (`skills/klaudia/ref/council.md`).
The hook is defense in depth, not a sandbox: a command hidden in an
interpreter call can still slip through.

Install: copy `skills/*` to `~/.claude/skills/` and `agents/` (with
`PROTOCOL.md` and `hooks/`, keep the hook executable) to `~/.claude/agents/`.

License: TBD by owner.
