# Mesh as code

The mesh is files in your repository, reviewed in pull requests like any other code. The hub
runs a copy of it, the **live mesh**, and that copy only changes through `plan` and `apply`.

```bash
orquesta-mesh plan
```

```
╭──────────────────── 📋 Plan ────────────────────╮
│  + agent reviewer                                │
│  + edge builder->reviewer:consulta               │
│  ~ edge architect->builder:encargo  {"approval": "owner"} -> {"approval": "none"}  ⚠ risky │
│  plan 3af1822d95db  2fc5fe94 → 59a661a0          │
╰──────────────────────────────────────────────────╯
```

```bash
orquesta-mesh apply          # applies the last plan made in this folder
```

- **Plans are bound to the live mesh.** A plan records the hash of the mesh it was made
  against. If someone applied something else in between, `apply` answers 409 and you plan again.
- **Risky changes need confirmation**: an encargo edge with `approval: "none"`, and moving
  `enforce` away from `on`. `apply` shows them and asks; `--yes` confirms in scripts.
- **New agents get tokens** on apply, written to `.mesh/tokens.json` (mode 0600) next to the hub.
- Only the owner token can plan and apply. Agents cannot change the mesh.

`orquesta-mesh check` validates the files locally, shows the graph and warns about engines
not on `PATH`, missing folders and folders that are not in a git repository. Run it in CI.

## Editor validation

New meshes include a `$schema` reference for JSON Schema-aware editors. The
[schema](../../schema/mesh.schema.json) describes the supported JSONC fields,
including inline agents, engines, edge kinds, approval and rate limits. It
validates documented types; the loader is permissive about some extra fields.
Cross-file references, duplicate names or edges, and self-edges are checked by
`orquesta-mesh check`, not by the schema. The schema does not replace runtime
policy checks. Schema validation uses a development dependency only.
