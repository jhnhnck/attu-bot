# codex migration

Codex instructions live in the root [AGENTS.md](../AGENTS.md). Reusable skills live in `/home/jhn/.codex/skills/`; project paths, execution ownership, conventions, and completion checks stay in the repository. The existing Claude instructions, skills, settings, and plan history remain usable.

## coverage

All 15 active project-local Claude skills are covered. There are no active project-local commands, rule files, or agent definitions to translate outside those skills and `CLAUDE.md`.

| source skill | codex destination | project override |
|---|---|---|
| `bug-hunt` | existing global skill | test runner, bridge/lifecycle diagnosis, async and logging pitfalls |
| `code-review` | existing global skill | repository boundaries, config checks, snowflakes, startup, mentions, migrations |
| `comment-style` | existing global skill | lowercase, reasoned `noqa`, punctuation |
| `commit-style` | existing global skill | complete task units, local commits authorized, no publishing |
| `feature-completion` | existing global skill | tests, config roundtrip, admin API, docs, lint checklist |
| `file-header` | existing global skill | Apache-2.0, current package breadcrumbs, pipe separator |
| `message-style` | existing global skill | structlog levels, bot voice, ephemeral errors, help text, emojis |
| `container-logs` | new global skill | prod default, explicit Compose path, journald selectors, renderer behavior |
| `docker-commands` | new global skill | test services, scripts, build targets, storage, deployment ownership |
| `docs-cleanup` | new global skill | retired paths, actual redirects, historical records, metadata |
| `ferretdb-quirks` | new global skill | active backend constraints, bridge reload, index rollout, cutover gate |
| `mediawiki-api` | new global skill | configured mounts, authentication timing, block retries, live-site limits |
| `mock-compensation` | new global skill | extension imports, predicate coverage, migration rollback tests |
| `pycord` | new global skill | singleton, extension and startup contracts, response/style guides |
| `pydantic` | new global skill | tiers, document/runtime hydration, admin reload, versioning |

Existing global planning skills supply the old review/integration/retro/triage/revision workflow. The referenced `to-do` source was found at `/home/jhn/.claude/skills/to-do/SKILL.md`; the small procedure needed here is included in `AGENTS.md`, without making backlog maintenance depend on an uninstalled skill.

## preserved state and adapted instructions

- `.claude/plans/` remains the canonical plan root, including archives, status tables, logs, bug records, and pre-mortems
- At migration, `mongo-cutover` and `startup-sequence` status tables both recorded every phase as not started; those records and `wave-state.json` remain unchanged
- The schedule's old Claude artifact URL is historical; local schedule maintenance requires no publishing API
- Main-agent execution remains allowed; subagents retain `trunk`-based worktree isolation and the prohibition on container tooling
- Retired runtime mechanics, installation paths, command placeholders, and tool allowlists are removed from new global skills
- Current tier-3 config has three plumbing steps; retired six-step web/form instructions are excluded
- Old `doombot` header examples are replaced by deriving breadcrumbs from the current package layout
- The old wiki skill's commit approval gate conflicts with standing authorization; Codex commits complete local work without asking
- The old wiki parser reference names `filter_links()`; the reusable skill directs callers to the documented `filter_wikilinks()` API
- The source FerretDB skill conflates the driver bulk-write API with the wire `bulkWrite` command; the project keeps its conservative restriction while the global skill requires checking actual driver commands
- Version snapshots and mutable image tags do not establish current live-service versions; future API/backend changes require fresh verification

## runtime configuration

The installed runtime reports `codex-cli 0.158.0`. Project `.claude/settings.json` contains permission allow entries and empty commit/PR attribution strings; no project hooks or MCP connections are configured there. No credentials were inspected or copied.

`AGENTS.md` supplies behavioral guidance through Codex's documented [instruction discovery](https://learn.chatgpt.com/docs/agent-configuration/agents-md). It does not enforce runtime permissions. [Codex configuration](https://learn.chatgpt.com/docs/config-file/config-reference) separately controls sandboxing and approvals; [skills](https://learn.chatgpt.com/docs/build-skills) provide reusable instructions.

| source setting | disposition |
|---|---|
| `WebFetch` domains and `WebSearch` allow entries | retain Claude settings; no speculative Codex tool-name translation or broader network permission |
| pytest, test runner, ruff, and Git Bash allow entries | commands documented in project guidance; managed Codex sandbox and command approvals remain authoritative |
| read permission for `~/.claude/skills/**` | no Codex dependency on that installation path; use installed Codex skills |
| empty commit/PR attribution | no equivalent attribution key established in the current configuration reference; global commit-style keeps messages body-free |
| hooks, MCP, custom agents | none present in the active project setup; no new connection or deployment hook |

No `.codex/config.toml` or execution policy is generated. Exact permission/attribution translation remains deferred; runtime enforcement must use supported configuration for the selected client rather than copying Claude JSON fields into instructions.

## validation

All eight new skills pass the installed skill-creator `quick_validate.py`. Global skills contain no project host/path/license defaults, old Claude tools, argument placeholders, or commit approval gates. Automatic skill selection remains enabled by default.

Representative checks cover the existing no-Discord/no-deploy rules, reuse of `feature-completion` with project checks, the missing `to-do` dependency, subagent container ownership, canonical plan paths, config hydration, and wiki/logging overrides. Repository references and new global skill dependencies are checked against their actual destinations; installed files are compared byte-for-byte with validated staging files. Instruction files stay within the documented default discovery size.

Application tests and container operations are not applicable to these instruction-only changes. Diff/whitespace checks and preservation of the original Claude files and plan state form the repository completion gate. Start a new Codex session to refresh instruction and skill discovery.

| applicable completion check | yes/no |
|---|---|
| all 15 source skills covered; seven reused and eight installed | yes |
| eight new skills validated; installed contents match staging | yes |
| repository references and required global skill destinations exist | yes |
| existing rules, project overrides, and missing dependency case reviewed | yes |
| global skills remain generic; no commit approval gate or old-runtime dependency | yes |
| original Claude files, plan status, archives, and schedule preserved | yes |
| instruction size, whitespace, and no-em-dash checks pass | yes |
| publication/deployment restrictions preserved; no live operations performed | yes |

### metadata

```yaml
last_updated: 2026-10-01
```
