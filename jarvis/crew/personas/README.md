# Vendored agent personas

Every `*.md` persona file in this folder comes from the open-source agency-agents project and is used under its MIT
licence, copied here as `AGENCY-AGENTS-LICENSE.txt` (copyright line: AgentLand Contributors). Keep that file with them.

| File | Source repository | Licence |
|---|---|---|
| `design-image-prompt-engineer.md` | https://github.com/msitarzewski/agency-agents | MIT |
| `design-visual-storyteller.md` | https://github.com/msitarzewski/agency-agents | MIT |
| `engineering-code-reviewer.md` | https://github.com/msitarzewski/agency-agents | MIT |
| `engineering-senior-developer.md` | https://github.com/msitarzewski/agency-agents | MIT |
| `engineering-technical-writer.md` | https://github.com/msitarzewski/agency-agents | MIT |
| `marketing-content-creator.md` | https://github.com/msitarzewski/agency-agents | MIT |
| `marketing-growth-hacker.md` | https://github.com/msitarzewski/agency-agents | MIT |
| `marketing-instagram-curator.md` | https://github.com/msitarzewski/agency-agents | MIT |
| `marketing-short-video-editing-coach.md` | https://github.com/msitarzewski/agency-agents | MIT |
| `research-synthesist.md` | https://github.com/msitarzewski/agency-agents | MIT |

The file name prefix (`design-`, `engineering-`, `marketing-`, `research-`) is the upstream category folder the file was taken from.
The files have not been edited here. This list was written from the repository's name and the licence file that came with the
files; the exact upstream commit was not recorded, so check upstream before relying on a file being current.

Jarvis injects a bounded excerpt of the matching persona into the relevant team role's prompt (`jarvis/brain/team.py`,
`PERSONA_FILES`). The rest of the upstream catalogue is not vendored; add more files from the same repository, list them in the
table above and map them in `PERSONA_FILES` to extend the roster.
