# Module templates

`pnpm new:module <name>` renders these files. Tokens:

| Token | Example (`time_entries`) |
|---|---|
| `__module__` | `time_entries`: Python package, table, permission and event prefix |
| `__path__` | `time-entries`: URL segment and web feature folder |
| `__Module__` | `TimeEntries`: class and component prefix |
| `__Heading__` | `Time entries`: the title of the module's panel |
| `__entity__` | `time_entry` |
| `__Entity__` | `TimeEntry`: entity and schema name |
| `__label__` | `time entries`: human-readable plural |
| `__Label__` | `Time entries`: the label of the module's group in a search | <!-- pack:app-search -->
| `__Title__` | `Time entries`: the label of the module's rows in a CSV export and import | <!-- pack:import-export -->

The templates follow the projects module, which is the reference
implementation. When you change a pattern there, change it here too;
`pnpm test:new-module` generates a sample module and runs the API and web
checks on it.
