# attubot / doom-bot

Discord bot for the Attu Project automating in-universe timekeeping, year-transition announcements, wiki management, and related utilities. Written in Python 3.13, shipped as a Docker container.

- [architecture](./architecture) - package layout, file roles, dependencies
- [config system](./config-system) - three-tier config, adding new fields
- [jhn's Playground proposal](./features/playground) - community features and per-guild settings
- [features](./features/eggs) - eggs, markers, reminders, starboard, tasks, timekeeping, ccboard
- [api reference](./api/nova-core/core) - signatures and docstrings for all workspace packages

## Contents

- [Home](/home)
- [Architecture](/architecture)
- [Config system](/config-system)
- **Features**
  - [jhn's Playground (proposal)](/features/playground)
  - [Eggs](/features/eggs)
  - [Markers](/features/markers)
  - [Reminders](/features/reminders)
  - [Starboard](/features/starboard)
  - [Tasks](/features/tasks)
  - [Timekeeping](/features/timekeeping)
  - [CCBoard](/features/ccboard)
- **Style**
  - [Embeds](/style/embed_usage)
  - [Buttons](/style/button_usage)
  - [Views](/style/view_usage)
  - [Selects](/style/select_usage)
  - [Commands](/style/command_usage)
- **API reference**
  - **nova-core**
    - [Core](/api/nova-core/core)
    - [Bridge](/api/nova-core/bridge)
    - [Database](/api/nova-core/database)
    - [Commands](/api/nova-core/commands)
    - [Tasks](/api/nova-core/tasks)
    - [CCBoard](/api/nova-core/ccboard)
    - [Eggs](/api/nova-core/eggs)
    - [Starboard](/api/nova-core/starboard)
    - [Reminders](/api/nova-core/reminders)
    - [Trees](/api/nova-core/trees)
    - [Wiki](/api/nova-core/wiki)
    - [Modlog](/api/nova-core/modlog)
  - **Packages**
    - [Attu Models](/api/attu-models)
    - [Attu Logging](/api/attu-logging)
    - [Attu Wiki](/api/attu-wiki)
    - [Attu Server](/api/attu-server)
- **Project notes**
  - [Architecture retrospective](/architecture-retrospective)
  - [Bugs](/bugs)
  - [Coverage](/coverage)
  - [To-do](/to-do)
  - [To-do template](/to-do-template)
