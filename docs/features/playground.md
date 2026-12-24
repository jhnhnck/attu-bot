# jhn's Playground

**proposal, 2026-12-24.** open `jhns-playground` to a personal community while keeping DoomBot's existing behavior in `attu-project`. both guilds share one bot account. guild settings determine which features run, which commands members see and how the bot speaks. the examples below describe proposed settings and cannot yet be applied through `nova-admin`.

## what members see

| feature | Attu Project | jhn's Playground |
|---|---|---|
| calendar | fixed-length years, PC and TT dates | Gregorian years displayed as `2026 AD` |
| year rollover | Attu markers, announcements and wiki update | annual markers, year links, statistics and an optional New Year's announcement |
| reminders | Haracalnde dates | real calendar dates |
| wiki | Attu Project wiki with authorized administration | English Wikipedia lookup and random articles |
| board | existing CCBoard configuration and history | separate CCBoard channel, voting rules and leaderboards |
| appearance | rotating bot avatar, role color, server icon and logo emoji | same avatar and matching DoomBot role color, unchanged server icon and logo emoji |
| personality | preserve existing wording and custom emojis | independent welcome, responses, reactions and streak messages |

Playground also gets welcome messages, [egg collection, hatching, gifts and leaderboards](eggs.md), and moderation logs in a restricted channel. keep debugging and maintenance commands limited to administrators.

## calendar and reminders

reuse the [calendar](timekeeping.md), [year markers](markers.md) and year records. add a Gregorian mode that computes each year's start and end from consecutive January 1 midnights in the configured time zone. this handles leap years and historical lookups without a fixed day count. a delayed job still records the calendar boundary as the start of the year.

- display `2026 AD` in lookups, search results, links and statistics. keep the decorative marker format with headings such as `# <<< Year 2026 AD >>>`
- post markers only in channels selected for Playground. rename the configured voice channel to `Current Year: 2026 AD` and publish the year's links
- make announcements optional and keep the Attu wiki update out of the Playground rollover
- hide manual time advancement, dilation, pause and epoch changes in Gregorian mode. enforce the same rules in admin operations
- extend [reminders](reminders.md) to validate actual month lengths and leap days. the current Haracalnde inputs assume twelve 30-day months

## wiki access

configure the full MediaWiki installation base URL per guild. the client appends `api.php` for page summaries and random articles and `rest.php/v1` for search. use site information for article links and the wiki's display name. changing the endpoint selects a different compatible wiki or language edition.

| proposed guild setting | Attu Project | jhn's Playground |
|---|---|---|
| `wiki.endpoint` | `https://attuproject.org/` | `https://en.wikipedia.org/w/` |
| `wiki.credentials` | `"attu"` | `null` |
| `wiki.activity_reactions` | `true` | `false` |
| `wiki.update_year` | `true` | `false` |

keep credential profiles in private deployment TOML. store only the profile name in the [guild configuration](../config-system.md). bind each profile to its authorized guilds and exact endpoint, including the installation path. reject mismatches before authentication. a guild without credentials uses an anonymous client and cannot run mutations, including scheduled writes.

keep `/wiki lookup` and `/wiki random`, including summaries, images, pagination and article links. keep each search view tied to its original wiki across restarts. omit `/wiki block` in Playground and reject unauthorized calls even if an old command remains visible.

## commands and personality

register guild-specific command groups where descriptions, options or subcommands differ. reuse the same handlers. for example, `/wiki lookup` can say “search Wikipedia” in Playground and “search the Attu wiki” in Attu. remove overlapping global registrations when moving a group to guild scope. apply feature settings to listeners and scheduled tasks as well as commands.

resolve each message from the guild override first, then its selected TOML profile under `config/personalities/`, then `default.toml`. preserve Attu's “weap” and “sweaps” wording in `attu.toml`. validate placeholders for each message before saving. keep calendar eras, scoring labels and permissions in their feature settings.

an illustrative `playground.toml` could contain the following entries.

```toml
[general]
welcome = "welcome to the playground {mention}"

[ccboard]
streak_3 = "**{user} is on a roll!**"
```

allow individual wording changes through `nova-admin` without a deployment. support listing profiles, previewing rendered messages, comparing overrides and resetting one key to its inherited value.

## shared appearance and emoji hosting

compute the avatar color once per rotation and apply it to each configured DoomBot role. keep the existing rotation schedule independent of Playground's Gregorian year. configure server icon and logo emoji updates separately from role updates. the bot's egg-count presence remains shared.

keep Playground as the host for the five egg emojis and six progress bar segments. select the host with an explicit `emoji_guild_id` so changing a guild's features cannot accidentally move emoji synchronization. egg inventories, threads and leaderboards stay local to each guild.

## boards, moderation and privacy

use [CCBoard](ccboard.md) with legacy Starboard disabled. configure Playground's channel, emoji weights, thresholds, super reaction bonus, points label, account links and display names independently. keep posts bot-authored so DoomBot can edit scores and preserve links. the [Rust delivery proposal](../architecture-retrospective.md#11-share-outbound-discord-delivery-in-the-rust-rewrite) covers queued moderation webhooks and bulk deletion summaries.

the December 23 backup contained 3,825 Playground messages across 24 channels. the existing bot stores messages and backfills readable history on startup. preserve those records pending a decision on historical data.

before opening the server, choose excluded channels and publish a short storage notice. apply exclusions to incoming messages, attachments, startup and manual backfills, quoted replies, board snapshots and moderation transcripts. keep private content out of public board posts.

| proposed retention policy | decision still needed |
|---|---|
| 30 days of ordinary message history | confirm the window and treatment of the existing archive |
| 90 days of moderation logs | confirm retention for stored records and Discord log posts |
| keep featured CCBoard snapshots beyond ordinary expiry | decide when deleted or removed posts lose their snapshots |

## rollout checks

1. capture the current Attu command list, wording and settings. verify they still work when Playground features are enabled or disabled
2. choose Playground's time zone, channels, role, voting rules, announcement preference and retention policy. review exclusions before enabling archive backfill
3. test December 31 rollover, February 29, a non-leap century and restart recovery offline. verify one marker per selected channel and no Attu wiki writes
4. check both guilds' command menus, wiki pagination, profile fallback and role colors. verify that a Playground request cannot use Attu credentials or publish to Attu channels
5. verify that an excluded message cannot reappear through backfill, a quoted reply, a board post or a deletion transcript

---

```yaml
last_updated: 2026-12-24
```
