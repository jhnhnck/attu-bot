# pre-mortem - CCBoard migration

**verdict:** proceed with revisions incorporated below

### risks

- [high] premise - legacy uses 1.5 for super reactions and checks each emoji separately. compare mixed votes, repeated voters and threshold crossings in phase 0
- [high] operational - restoring the database cannot restore Discord posts. rehearse an interrupted import and compare post IDs before allowing any regeneration
- [high] integration - the two listeners have independent gates. test refusal with either enabled and check for in-flight legacy writes before copying
- [high] dependency - missing originals and partial reaction pages limit recovery. count placeholders and compare a dry run against known missing and recent messages
- [medium] performance - time the full copy in rehearsal and stop if it exceeds the maintenance window
- [medium] expertise - verify a backup by restoring to an isolated target and checking collection counts
- [low] scope - keep new weights and legacy deletion out of cutover. inspect the settings diff

### walking-skeleton check

phase 0 exercises the CLI, admin forwarding, bot handler and real database conversion offline. rehearsal adds the authorized external checks before the live switch.
