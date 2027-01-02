# Skills and MCP servers

Status: **implemented, Unit + Browser tested in the developer container; Windows CI run pending.** Code skills and MCP servers rely on
the Windows Job Object sandbox (`winapp/jobobject.py`); in the developer container the job object is replaced by a test stand-in, so
the confinement itself is only proven by the Windows CI suite.

Code: `pacman_ai/skillhub/` (manifest, sources, store, runner, mcp, schema, tools), page back end `pacman_ai/winapp/skills_page.py`,
developer kit `scripts/dev/skill.py`, samples in `pacman_ai/skillhub/samples/`. The older systems are kept: learned recipes
(`intel/skills.py`), advice-only SKILL.md imports (`intel/skillpack.py`) and Python plugins (`ext/plugins.py`).

## What a skill is

A folder with `skill.json` and/or `SKILL.md` (the open SKILL.md-with-frontmatter format). Kinds:

| kind | what it does | runs code? | asks? |
|---|---|---|---|
| instructions | guidance text shown to the model when a request matches | no | no (it grants nothing) |
| workflow | a saved sequence of existing Pakman tools with typed `{{param}}` placeholders | no | each step goes through the Guardian as usual |
| code | a Python or PowerShell entry script | yes, only in the Windows sandbox | always (risk 3) |

Manifest keys: `name`, `version` (semver), `description`, `kind`, `triggers`, `examples`, `permissions`, `dependencies`
(`tools`, `skills`, `pakman` version), `params` (JSON-schema subset), `steps` (workflow), `entry` (code), `tests`, `instructions`,
`author`, `license`, `homepage`.

## Safety rules

- **Review before install.** `skills.inspect` (or the Skills page's Review button) shows files, permissions and the real tools they
  reach with their risk, warnings, provenance and a SHA-256 of the exact content. `skills.install` must be given that hash; if the
  source changed in between it refuses. Installing always asks.
- **Pinned sources only.** Remote skills come from `github:owner/repo@<40-char commit>[/folder]` (downloaded as an archive from
  codeload.github.com) or `git+https://host/repo.git@<commit>#folder` (Git for Windows; hooks off, symlinks off, only https). Branches and
  tags are refused because they can change after review.
- **Files.** Text, JSON, Python, PowerShell, CSV, YAML and images only; no programs, links, junctions, `..` or absolute paths in zips;
  200 files / 8 MB maximum.
- **Permissions.** A workflow step must be covered by a declared permission pattern. Blanket patterns (`*`) and tools a skill can never
  get (skill/plugin/MCP management, vault, permissions, self-modification, emergency stop, shell/sandbox/admin execution) are refused
  at install and checked again at every run. Your own per-tool rules (Security page) still apply. Steps of imported workflows run as
  untrusted, so medium-risk steps ask.
- **Tamper detection.** Installed files are re-hashed before every use; a changed skill is disabled and a security alert is raised.
- **Trust.** "Trusted" means the source matches a prefix you listed in `skills.trusted_sources`, is a shipped sample, or was made by
  you. There is **no publisher signature check yet**.
- **Code skills** get their parameters in a JSON file (never on a command line), run in a scratch copy with a cleaned environment (no API
  keys), memory/process caps and UI restrictions. They are **not** cut off from your files or the network; the review says so.

## Lifecycle

`skills.list / find / show / inspect / install / create / run / test / validate / enable / disable / rollback / uninstall`.
Updates keep up to three earlier versions for `skills.rollback`. Developer kit:

    py scripts/dev/skill.py new C:\work\my-skill workflow
    py scripts/dev/skill.py validate C:\work\my-skill
    py scripts/dev/skill.py test C:\work\my-skill

Discovery is on demand: for each request only the best one or two enabled skills (by description, examples and triggers) are put in
the prompt, labelled as untrusted advice, and `skills.run` is offered only then.

## MCP servers (stdio)

`mcp.add` stores the program, arguments, environment (secrets only as `vault:<name>` references) and folder. Nothing starts until
`mcp.approve`, which records a launch fingerprint: program path, program file SHA-256, arguments, environment and folder. If any of
those change, the server will not start until approved again. Each server runs in a Windows Job Object (killed with all its children on
disconnect, revoke, Pakman exit or Emergency Stop) with a cleaned environment.

Tools default to **ask**. `mcp.policy` sets ask / allow / deny per tool; allow is bound to a hash of the tool's name, description and
input schema, so if the server changes them later the tool asks again and an alert is raised. Arguments are validated against the
tool's schema before sending; each request has a timeout (a timed-out server is ended); results are capped and always marked as
untrusted data. Pakman offers servers no sampling, roots or elicitation. `.cmd/.bat` launchers (npx.cmd) may not receive cmd.exe
metacharacters in their arguments.

## Known limitations

- No signature verification of skill publishers (only commit pinning, content hashes and your trusted-source list).
- The code sandbox does not isolate files or network (Windows Job Object limits only).
- MCP: stdio transport only (no HTTP/SSE), tools only (no resources/prompts), no OAuth.
- MCP tool descriptions are not put into the model prompt automatically (to avoid tool-description injection); the model lists them
  with `mcp.tools` and the output is marked untrusted.
