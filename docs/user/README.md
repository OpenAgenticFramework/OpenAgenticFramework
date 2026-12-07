# User help

Short, task-based pages for the people who use OpenAgenticFramework day to day: what each screen
is for, what you can do there, and the limits you will meet. Each page exists in English and in
Spanish.

| Page | English | Español |
|---|---|---|
| Your workspace | [workspace](en/workspace.md) | [espacio de trabajo](es/workspace.md) |
| Connections | [connections](en/connections.md) | [conexiones](es/connections.md) |
| Agents | [agents](en/agents.md) | [agentes](es/agents.md) |
| Knowledge, notes and conversations | [knowledge](en/knowledge.md) | [conocimiento](es/knowledge.md) |
| Tests | [tests](en/tests.md) | [pruebas](es/tests.md) |
| The assistant | [assistant](en/assistant.md) | [asistente](es/assistant.md) |
| Runs | [runs](en/runs.md) | [ejecuciones](es/runs.md) |
| Templates | [templates](en/templates.md) | [plantillas](es/templates.md) |
| Buyers | [buyers](en/buyers.md) | [compradores](es/buyers.md) |

## For maintainers

- The screens' **Read more** links go to [`docs/help/`](../help/): one short page per navigation
  area, which points at the pages here in both languages.
- `scripts/contracts/check_user_help.py` checks this folder and `docs/help/`: every page has its
  twin in the other language and the required sections, every link and heading anchor resolves,
  and the platform's internal word for a workspace never appears. Run it from the repository root:

  ```bash
  python3 -I scripts/contracts/check_user_help.py
  python3 -I scripts/contracts/check_user_help.py --ui ../oaf-ui   # also checks the UI's help links
  ```

- Labels in bold are copied from the UI's catalogues (`oaf-ui/src/i18n/en.json` and `es.json`). When
  a label changes there, change it here.
- **Templates** and **Buyers** describe areas that have not landed yet: each says so, and says
  what the area will hold, because the screen's **Read more** link is the only next step an
  empty area offers. Revisit both when their screens are built.
- Workflow pages are added to this folder in phase 4.
